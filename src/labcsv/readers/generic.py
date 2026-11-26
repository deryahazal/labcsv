"""Generic single-table CSV/TSV reader. Issues #6 and #7.

Line accounting (every line gets exactly one kind):

- above the header: ``blank`` or ``meta`` (``key: value`` pairs are collected);
- header row and optional unit row: ``header``;
- from the first data row to the end of the file: ``blank``, ``data`` (the
  expected number of fields) or ``issue`` (wrong field count, broken quoting).

Nothing is dropped: an issue line stays in ``ParsedFile.lines`` with its reason.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path

from labcsv.lines import LineKind, SourceLine
from labcsv.readers.base import Block, MetaValue, ParsedFile, RawRow
from labcsv.sniff import Analysis, analyse, detect_delimiter, split_lines, split_row

BLOCK_ID = "0"
_META_SPLIT = re.compile(r"\s*[:=]\s*")
_HAS_LETTER = re.compile(r"[^\W\d_]")


class GenericReader:
    name = "generic"

    def can_read(self, head: str) -> bool:
        lines, _ = split_lines(head)
        delimiter, _, _ = detect_delimiter(lines)
        return delimiter is not None

    def read(self, path: Path) -> ParsedFile:
        return read_analysis(path, analyse(path.read_bytes()))


def _meta_pair(line: str, delimiter: str) -> tuple[str, str] | None:
    """``key: value``, ``key = value`` or ``key<delimiter>value``; key must contain a letter."""
    text = line.strip()
    parts = _META_SPLIT.split(text, maxsplit=1)
    if len(parts) == 2 and _HAS_LETTER.search(parts[0]):
        return parts[0], parts[1].strip()
    row = split_row(text, delimiter)
    if row and len(row) >= 2 and _HAS_LETTER.search(row[0]):
        return row[0].strip(), delimiter.join(row[1:]).strip()
    return None


def read_analysis(path: Path, a: Analysis) -> ParsedFile:
    lines = a.lines
    warnings = list(a.decoded.warnings)
    if a.line_ending == "mixed":
        warnings.append("mixed line endings")

    def build(
        source: Sequence[SourceLine],
        blocks: tuple[Block, ...] = (),
        meta: dict[str, MetaValue] | None = None,
    ) -> ParsedFile:
        return ParsedFile(
            path=path,
            reader=GenericReader.name,
            encoding=a.decoded.encoding,
            has_bom=a.decoded.has_bom,
            delimiter=a.delimiter or "",
            decimal=a.decimal,
            lines=tuple(source),
            blocks=blocks,
            meta=meta or {},
            warnings=tuple(warnings),
            ambiguities=a.ambiguities,
            line_ending=a.line_ending,
        )

    layout = a.layout
    if a.delimiter is None or a.n_fields is None or layout.data_start is None:
        warnings.append("no data table found")
        return build(
            [
                SourceLine(i + 1, raw, LineKind.META if raw.strip() else LineKind.BLANK)
                for i, raw in enumerate(lines)
            ]
        )

    delimiter, n_fields, data_start = a.delimiter, a.n_fields, layout.data_start
    table_top = layout.header if layout.header is not None else data_start
    header_rows = {i for i in (layout.header, layout.unit) if i is not None}

    source: list[SourceLine] = []
    data_rows: list[RawRow] = []
    meta: dict[str, MetaValue] = {}

    for i, raw in enumerate(lines):
        number = i + 1
        if not raw.strip():
            source.append(SourceLine(number, raw, LineKind.BLANK))
        elif i in header_rows:
            source.append(SourceLine(number, raw, LineKind.HEADER, BLOCK_ID))
        elif i < table_top:
            source.append(SourceLine(number, raw, LineKind.META))
            pair = _meta_pair(raw, delimiter)
            if pair is None:
                continue
            key, value = pair
            if key in meta:
                warnings.append(
                    f"line {number}: duplicate metadata key {key!r} "
                    f"(first value kept, from line {meta[key].line})"
                )
            else:
                meta[key] = MetaValue(value, number)
        elif i < data_start:
            # Cannot happen by construction (only blank lines separate header
            # and data), but the accounting must stay complete regardless.
            reason = "text between header and data"
            source.append(SourceLine(number, raw, LineKind.ISSUE, BLOCK_ID, reason))
        else:
            row = split_row(raw, delimiter)
            if row is None:
                source.append(
                    SourceLine(number, raw, LineKind.ISSUE, BLOCK_ID, "unbalanced quotes")
                )
            elif len(row) != n_fields:
                reason = f"expected {n_fields} fields, found {len(row)}"
                source.append(SourceLine(number, raw, LineKind.ISSUE, BLOCK_ID, reason))
            else:
                source.append(SourceLine(number, raw, LineKind.DATA, BLOCK_ID))
                data_rows.append(RawRow(number, row))

    if layout.header is not None:
        columns = tuple(c.strip() for c in split_row(lines[layout.header], delimiter) or ())
    else:
        columns = tuple(f"column_{k + 1}" for k in range(n_fields))
        warnings.append("no header row; columns named column_1, column_2, ...")

    units: tuple[str | None, ...] | None = None
    if layout.unit is not None:
        units = tuple(c.strip() or None for c in split_row(lines[layout.unit], delimiter) or ())

    if len(set(columns)) != len(columns):
        warnings.append(f"duplicate column names in header: {list(columns)}")
        return build(source, (), meta)

    block = Block(
        id=BLOCK_ID,
        header_line=None if layout.header is None else layout.header + 1,
        columns=columns,
        units=units,
        unit_line=None if layout.unit is None else layout.unit + 1,
        rows=tuple(data_rows),
    )
    return build(source, (block,), meta)
