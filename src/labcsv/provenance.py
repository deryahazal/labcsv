"""Per-file provenance record (``<file>.provenance.json``). Issue #13.

The record says where every number came from: the source file (by SHA-256),
the reader, the template version, the decimal mark and its origin, the unit
factors, the conditions and their origin, line and table counts, problems and
warnings. With the same input and settings, every field except
``created_utc`` is identical between runs.

With ``redact=True`` file metadata that can identify people, places or
instruments (operator names, serial numbers, absolute paths) is masked.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

from labcsv import __version__
from labcsv.convert import ConditionValue, ConversionResult
from labcsv.readers.base import MetaValue, ParsedFile
from labcsv.template import Template, select_blocks

REDACTED = "[redacted]"
# Metadata keys (case-insensitive substrings) masked by --redact.
_SENSITIVE_KEY = re.compile(r"SERIAL|OPERATOR|USER|AUTHOR|OWNER|PSTAT|COMPUTER|HOST", re.I)
# Values that look like absolute paths: C:\..., \\server\..., /home/...
_ABSOLUTE_PATH = re.compile(r"^(?:[A-Za-z]:[\\/]|\\\\|/)")


def sha256_file(path: Path) -> str:
    """Hex SHA-256 digest of the file's exact bytes."""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def file_id(path: Path) -> str:
    """Stable short id: the first 12 hex characters of the SHA-256 digest."""
    return sha256_file(path)[:12]


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _metadata(meta: Mapping[str, MetaValue], redact: bool) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, mv in meta.items():
        value = mv.value
        if redact and (_SENSITIVE_KEY.search(key) or _ABSOLUTE_PATH.match(value.strip())):
            value = REDACTED
        out[key] = {"value": value, "line": mv.line}
    return out


def _condition(c: ConditionValue) -> dict[str, Any]:
    data: dict[str, Any] = {"value": c.value, "origin": c.origin}
    if c.file_key is not None:
        data["file_key"] = c.file_key
    if c.line is not None:
        data["line"] = c.line
    return data


def _relative(path: Path | None) -> str | None:
    return None if path is None else str(PurePosixPath(*path.parts))


def build_record(
    *,
    pf: ParsedFile,
    template: Template,
    result: ConversionResult,
    source_relative: Path,
    source_sha256: str,
    output_relative: Path | None,
    output_sha256: str | None,
    redact: bool = False,
    created_utc: str | None = None,
) -> dict[str, Any]:
    counts = pf.counts()
    selected = {id(b) for b in select_blocks(pf, template.signature.tables)}
    record: dict[str, Any] = {
        "labcsv_version": __version__,
        "status": result.status.value,
        "reader": pf.reader,
        "template": {"id": template.id, "version": template.version},
        "source": {
            "path_relative": _relative(source_relative),
            "sha256": source_sha256,
            "file_id": result.file_id,
            "encoding": pf.encoding,
            "has_bom": pf.has_bom,
            "line_ending": pf.line_ending,
            "delimiter": pf.delimiter,
            "decimal_detected": pf.decimal,
        },
        "output": None
        if output_relative is None
        else {"path_relative": _relative(output_relative), "sha256": output_sha256},
        "decimal_used": {"mark": result.decimal, "origin": result.decimal_origin},
        "fields": {
            f.target: {
                "source_column": f.source,
                "quantity": f.quantity,
                "from_unit": f.unit,
                "factor": str(f.factor),
            }
            for f in result.fields
        },
        "aux_columns": list(result.aux_columns),
        "conditions": {k: _condition(c) for k, c in result.conditions.items()},
        "conflicts": {k: [_condition(c) for c in cs] for k, cs in result.conflicts.items()},
        "metadata": _metadata(pf.meta, redact),
        "redacted": redact,
        "lines": {
            "total": counts.total,
            "header": counts.header,
            "meta": counts.meta,
            "blank": counts.blank,
            "data": counts.data,
            "issue": counts.issue,
        },
        "tables": [
            {
                "id": b.id,
                "selected": id(b) in selected,
                "header_line": b.header_line,
                "unit_line": b.unit_line,
                "declared_rows": b.declared_rows,
                "read_rows": len(b.rows),
            }
            for b in pf.blocks
        ],
        "points": len(result.points),
        "missing_cells": result.missing_cells,
        "flagged_points": result.flagged_points,
        "drift": [{"key": d.key, "expected": d.expected, "found": d.found} for d in result.drift],
        "problems": [
            {"line": p.line, "column": p.column, "reason": p.reason} for p in result.problems
        ],
        "warnings": list(result.warnings),
        "ambiguities": list(pf.ambiguities),
        "created_utc": created_utc or utc_now(),
    }
    return record


def error_record(
    *,
    template: Template,
    source_relative: Path,
    source_sha256: str | None,
    message: str,
    created_utc: str | None = None,
) -> dict[str, Any]:
    """Minimal record for a file that raised an unexpected exception."""
    return {
        "labcsv_version": __version__,
        "status": "error",
        "template": {"id": template.id, "version": template.version},
        "source": {"path_relative": _relative(source_relative), "sha256": source_sha256},
        "output": None,
        "problems": [{"line": None, "column": None, "reason": message}],
        "created_utc": created_utc or utc_now(),
    }


def dumps(record: Mapping[str, Any]) -> str:
    """Deterministic JSON text (key order as built, UTF-8, LF, final newline)."""
    return json.dumps(record, indent=2, ensure_ascii=False) + "\n"
