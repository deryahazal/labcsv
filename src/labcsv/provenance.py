"""Per-file provenance record (``<file>.provenance.json``). Issue #13.

The record says where every number came from: the source file (by SHA-256),
the reader, the template version, the decimal mark and its origin, the unit
factors, the conditions and their origin, line and table counts, problems and
warnings. With the same input and settings, every field except
``created_utc`` is identical between runs.

With ``redact=True`` values that can identify people, places or instruments
(operator names, serial numbers, absolute paths; for EC-Lab files also file
names, addresses and comments) are masked wherever they appear: metadata,
conditions, conflicts, problems, warnings, and (in ``labcsv.batch``) the
summary.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import replace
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
# Metadata names masked for one reader only, compared as a whole. A key such as
# "Saved on / File" or "Comments #2" is taken apart into its names first.
_SENSITIVE_NAMES: dict[str, frozenset[str]] = {
    "biologic_mpt": frozenset(
        {
            "User",
            "File",
            "Directory",
            "Host",
            "Address",
            "Device",
            "Run on channel",
            "Loaded Setting File",
            "Comments",
        }
    ),
}
_REPEAT_SUFFIX = re.compile(r" #[0-9]+$")
# The serial number inside "SP-200 (SN 0763)", masked also on its own.
_SERIAL = re.compile(r"\bSN\s*[^\s()]+")
# Values that look like absolute paths: C:\..., \\server\..., /home/...
_ABSOLUTE_PATH = re.compile(r"^(?:[A-Za-z]:[\\/]|\\\\|/)")
# Absolute paths inside free text (problem messages, exception text). A path
# may contain spaces ("C:\Users\Jane Doe\..."), so a quoted path is masked up
# to its closing quote and an unquoted one up to the next quote or line end.
_PATH_START = r"(?:(?<![\w])[A-Za-z]:[\\/]|\\\\|(?<![\w.])/(?:[^\s/'\"]+/)+)"
_PATH_IN_TEXT = re.compile(
    rf"'{_PATH_START}[^'\n]*'"
    rf"|\"{_PATH_START}[^\"\n]*\""
    rf"|{_PATH_START}[^'\"\n]*"
)
# Values masked even where they appear unquoted: long enough and not just a
# number, so that "line 1000" or "1.2024" survive a serial number 1000 or 2024.
_MIN_BARE = 4
_HAS_LETTER = re.compile(r"[^\W\d_]")
_IP_ADDRESS = re.compile(r"[0-9]{1,3}(?:\.[0-9]{1,3}){3}")


class Redactor:
    """Masks identifying values everywhere they occur, not only in ``metadata``.

    The values come from sensitive metadata keys, values that are absolute
    paths, and conditions whose name or file key is sensitive (``--set
    operator=...``). Free text (problems, warnings, the summary) is masked by
    value, and absolute paths in it are masked by pattern. ``reader`` adds the
    names that are sensitive in the files of that reader.
    """

    def __init__(
        self,
        meta: Mapping[str, MetaValue] | None = None,
        conditions: Mapping[str, ConditionValue] | None = None,
        conflicts: Mapping[str, tuple[ConditionValue, ...]] | None = None,
        reader: str | None = None,
    ) -> None:
        self._names = _SENSITIVE_NAMES.get(reader or "", frozenset())
        values = {mv.value.strip() for k, mv in (meta or {}).items() if self.hides(k, mv.value)}
        for name, c in (conditions or {}).items():
            if self.sensitive_condition(name, c):
                values.add(c.value.strip())
        for name, cs in (conflicts or {}).items():
            values.update(c.value.strip() for c in cs if self.sensitive_condition(name, c))
        if self._names:
            values |= {m[0] for v in values for m in _SERIAL.finditer(v)}
        values.discard("")
        self.values = sorted(values, key=len, reverse=True)

    def _sensitive_key(self, key: str) -> bool:
        names = (_REPEAT_SUFFIX.sub("", part) for part in key.split(" / "))
        return bool(_SENSITIVE_KEY.search(key)) or any(n in self._names for n in names)

    def hides(self, key: str, value: str) -> bool:
        """The value of this metadata key must not be shown."""
        return self._sensitive_key(key) or bool(_ABSOLUTE_PATH.match(value.strip()))

    def sensitive_condition(self, name: str, c: ConditionValue) -> bool:
        return self.hides(name, c.value) or bool(c.file_key and self._sensitive_key(c.file_key))

    def text(self, text: str) -> str:
        """Mask sensitive values (quoted, or as whole tokens) and absolute paths."""
        for v in self.values:
            text = text.replace(repr(v), repr(REDACTED))
            if len(v) >= _MIN_BARE and (_HAS_LETTER.search(v) or _IP_ADDRESS.fullmatch(v)):
                text = re.sub(rf"(?<![\w.]){re.escape(v)}(?![\w.])", REDACTED, text)
        return _PATH_IN_TEXT.sub(_mask_path, text)

    def value(self, value: str) -> str:
        """Mask a whole value that is not sensitive by its own name.

        A value equal to a sensitive one is masked even if it is short
        (``Bob``). Only numbers of up to three characters are kept: a model
        number 1 must not hide every other 1.
        """
        text = value.strip()
        if text in self.values and (len(text) >= _MIN_BARE or _HAS_LETTER.search(text)):
            return REDACTED
        return self.text(value)

    def condition(self, name: str, c: ConditionValue) -> ConditionValue:
        """Mask a condition by its name or file key, else like any other value."""
        hidden = self.sensitive_condition(name, c)
        return replace(c, value=REDACTED if hidden else self.value(c.value))


def _mask_path(m: re.Match[str]) -> str:
    quote = m[0][0]
    return f"{quote}{REDACTED}{quote}" if quote in "'\"" else REDACTED


def redactor_for(pf: ParsedFile, result: ConversionResult) -> Redactor:
    return Redactor(pf.meta, result.conditions, result.conflicts, pf.reader)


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


def _metadata(meta: Mapping[str, MetaValue], r: Redactor | None) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, mv in meta.items():
        value = mv.value
        if r is not None:
            value = REDACTED if r.hides(key, value) else r.value(value)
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
    r = redactor_for(pf, result) if redact else None

    def text(s: str) -> str:
        return s if r is None else r.text(s)

    def condition(name: str, c: ConditionValue) -> dict[str, Any]:
        return _condition(c if r is None else r.condition(name, c))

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
            "decimal_detected": result.decimal_detected,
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
        "conditions": {k: condition(k, c) for k, c in result.conditions.items()},
        "conflicts": {k: [condition(k, c) for c in cs] for k, cs in result.conflicts.items()},
        "metadata": _metadata(pf.meta, r),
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
        # Only for templates that declare codes: other records stay as they were.
        **(
            {"missing_codes": {c: dict(n) for c, n in result.missing_codes.items()}}
            if template.missing_values
            else {}
        ),
        "flagged_points": result.flagged_points,
        "drift": [{"key": d.key, "expected": d.expected, "found": d.found} for d in result.drift],
        "problems": [
            {"line": p.line, "column": p.column, "reason": text(p.reason)} for p in result.problems
        ],
        "warnings": [text(w) for w in result.warnings],
        "ambiguities": [text(a) for a in result.ambiguities],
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
    redact: bool = False,
) -> dict[str, Any]:
    """Minimal record for a file that raised an unexpected exception."""
    if redact:
        message = Redactor().text(message)
    return {
        "labcsv_version": __version__,
        "status": "error",
        "template": {"id": template.id, "version": template.version},
        "source": {"path_relative": _relative(source_relative), "sha256": source_sha256},
        "output": None,
        "redacted": redact,
        "problems": [{"line": None, "column": None, "reason": message}],
        "created_utc": created_utc or utc_now(),
    }


def dumps(record: Mapping[str, Any]) -> str:
    """Deterministic JSON text (key order as built, UTF-8, LF, final newline)."""
    return json.dumps(record, indent=2, ensure_ascii=False) + "\n"
