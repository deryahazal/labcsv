"""Gamry Framework DTA text reader. Issues #11 and #12.

Layout of a DTA file (tab-separated, checked against the gamry-parser test
files in tests/fixtures/gamry_parser):

    EXPLAIN
    TAG	CHRONOA
    DATE	LABEL	3/10/2019	Date
    NOTES	NOTES	1	&Notes...          <- the next 1 line is note text
    <note line>
    ...                                   <- KEY<TAB>TYPE<TAB>VALUE<TAB>label
    CURVE	TABLE	5258                  <- table start, optional declared rows
    <TAB>Pt	T	Vf	Im	...              <- column header (leading tab)
    <TAB>#	s	V vs. Ref.	A	...       <- unit row
    <TAB>0	0	-5.4E-004	...          <- data rows (leading tab)
    CURVE2	TABLE                         <- CV files: one table per cycle

Line accounting: ``EXPLAIN``, parameter lines and note lines are ``meta``;
table start, column header and unit row are ``header``; data rows are
``data``; a row with the wrong number of fields, or a tab-indented line
outside a table, is ``issue``. The leading empty field of indented lines is
an indentation artifact and is not a column.

Scope for v0.1: CV and chronoamperometry. Measured potential is ``Vf``,
measured current is ``Im``. Every table is read; the template chooses which
ones to convert. The declared row count (``CURVE TABLE 5258``) is kept so
that a truncated file can be detected.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from labcsv.lines import LineKind, SourceLine
from labcsv.readers.base import Block, MetaValue, ParsedFile, RawRow
from labcsv.sniff import (
    decide_decimal,
    decode_bytes,
    is_numeric_row,
    numeric_cells,
    split_lines,
)

# ASCII digits only: str.isdigit() also accepts superscript two, which int() rejects.
_COUNT = re.compile(r"[0-9]+")
# int() may refuse a longer text, depending on the Python version and settings;
# 640 digits is the lowest limit Python can be set to.
_MAX_COUNT_DIGITS = 640

SIGNATURE_LINE = "EXPLAIN"
_TAB = "\t"


@dataclass
class _Table:
    name: str
    declared_rows: int | None
    phase: str = "header"  # header -> units -> data
    header_line: int | None = None
    columns: tuple[str, ...] = ()
    unit_line: int | None = None
    units: tuple[str | None, ...] | None = None
    rows: list[RawRow] = field(default_factory=list)
    line_indexes: list[int] = field(default_factory=list)  # indexes into source lines


def _count(text: str) -> int | None:
    text = text.strip()
    digits = text.lstrip("0") or "0"
    if _COUNT.fullmatch(text) is None or len(digits) > _MAX_COUNT_DIGITS:
        return None
    return int(digits)


def _too_long(text: str) -> bool:
    """A count of digits only that ``_count`` does not read."""
    return _COUNT.fullmatch(text) is not None and _count(text) is None


def _table_start(fields: list[str]) -> tuple[str, int | None, str] | None:
    """``(name, declared rows, declared text)`` for a ``NAME<TAB>TABLE[<TAB>n]`` line."""
    if len(fields) >= 2 and fields[0] and fields[1].strip() == "TABLE":
        declared = fields[2].strip() if len(fields) >= 3 else ""
        return fields[0].strip(), _count(declared), declared
    return None


class GamryDtaReader:
    name = "gamry_dta"

    def can_read(self, head: str) -> bool:
        """The first non-blank line is ``EXPLAIN``, whatever the line endings."""
        lines, _ = split_lines(head.lstrip(chr(0xFEFF)))
        first = next((ln.strip() for ln in lines if ln.strip()), "")
        return first == SIGNATURE_LINE

    def read(self, path: Path) -> ParsedFile:
        decoded = decode_bytes(path.read_bytes())
        lines, ending = split_lines(decoded.text)
        warnings = list(decoded.warnings)
        if ending == "mixed":
            warnings.append("mixed line endings")

        source: list[SourceLine] = []
        meta: dict[str, MetaValue] = {}
        blocks: list[Block] = []
        table: _Table | None = None
        table_starts: dict[str, int] = {}  # table name -> line of its first start
        notes_left = 0

        def add(
            number: int,
            raw: str,
            kind: LineKind,
            block: str | None = None,
            reason: str | None = None,
        ) -> None:
            source.append(SourceLine(number, raw, kind, block, reason))

        def close() -> None:
            nonlocal table
            if table is None:
                return
            t, table = table, None
            if t.phase == "header":
                for i in t.line_indexes:
                    source[i] = _as_issue(source[i], f"table {t.name} has no column header")
                warnings.append(f"table {t.name}: incomplete header")
                return
            try:
                blocks.append(
                    Block(
                        id=t.name,
                        header_line=t.header_line,
                        columns=t.columns,
                        units=t.units,
                        unit_line=t.unit_line,
                        rows=tuple(t.rows),
                        declared_rows=t.declared_rows,
                    )
                )
            except ValueError as exc:
                for i in t.line_indexes:
                    source[i] = _as_issue(source[i], str(exc))
                warnings.append(str(exc))

        for index, raw in enumerate(lines):
            number = index + 1
            fields = raw.split(_TAB)

            if notes_left > 0:
                add(number, raw, LineKind.META)
                notes_left -= 1
                continue

            if table is not None and raw.startswith(_TAB):
                if table.phase == "data":
                    _add_data(table, number, raw, fields[1:], source)
                    continue
                cells = tuple(c.strip() for c in fields[1:])
                if table.phase == "header":
                    table.columns, table.header_line, table.phase = cells, number, "units"
                    table.line_indexes.append(len(source))
                    add(number, raw, LineKind.HEADER, table.name)
                elif (
                    table.phase == "units"
                    and len(cells) == len(table.columns)
                    and not is_numeric_row(cells)
                ):
                    table.units = tuple(c or None for c in cells)
                    table.unit_line, table.phase = number, "data"
                    table.line_indexes.append(len(source))
                    add(number, raw, LineKind.HEADER, table.name)
                else:
                    table.phase = "data"  # numeric or wrong width: there is no unit row
                    _add_data(table, number, raw, fields[1:], source)
                continue

            if not raw.strip():
                add(number, raw, LineKind.BLANK)
                continue

            close()
            start = _table_start(fields)
            if start is not None:
                name, declared, declared_text = start
                too_long = _too_long(declared_text)
                if declared_text and declared is None and not too_long:
                    warnings.append(
                        f"line {number}: table {name} row count {declared_text!r} "
                        "is not a number; the row count is not checked"
                    )
                table = _Table(name=name, declared_rows=declared)
                table.line_indexes.append(len(source))
                first = table_starts.setdefault(name, number)
                if first != number:
                    # Two tables with one name would share one measurement id.
                    reason = f"table name {name!r} repeats (first at line {first})"
                    add(number, raw, LineKind.ISSUE, name, reason)
                elif too_long:
                    # Whatever the number is, no file has that many rows.
                    reason = (
                        f"table {name} declares a row count of {len(declared_text)} digits, "
                        "more rows than any file has"
                    )
                    add(number, raw, LineKind.ISSUE, name, reason)
                else:
                    add(number, raw, LineKind.HEADER, name)
            elif raw.startswith(_TAB):
                add(number, raw, LineKind.ISSUE, reason="indented line outside a table")
            else:
                add(number, raw, LineKind.META)
                key = fields[0].strip()
                if len(fields) >= 3:
                    value = fields[2].strip()
                elif len(fields) == 2:
                    value = fields[1].strip()
                else:
                    value = ""
                if len(fields) >= 3 and fields[1].strip() == "NOTES":
                    count = _count(value)
                    if _too_long(value):
                        warnings.append(
                            f"line {number}: NOTES count of {len(value)} digits is not used"
                        )
                    elif count is None:
                        warnings.append(f"line {number}: NOTES count {value!r} is not a number")
                    else:
                        notes_left = count
                if key and key != SIGNATURE_LINE:
                    if key not in meta:
                        meta[key] = MetaValue(value, number)
                    elif meta[key].value == value:
                        warnings.append(f"line {number}: duplicate parameter {key!r}")
                    else:
                        # The values are not repeated here: they may be masked by --redact.
                        reason = (
                            f"parameter {key!r} repeats with a different value "
                            f"(line {meta[key].line} is kept)"
                        )
                        source[-1] = _as_issue(source[-1], reason)
        close()

        if notes_left > 0:
            warnings.append(f"file ends {notes_left} note line(s) early")

        # Columns are compared within each table only: OCVCURVE and CURVE have
        # different columns at the same positions.
        decimal, ambiguities = decide_decimal(
            [c for b in blocks for c in numeric_cells([r.cells for r in b.rows])]
        )
        if not blocks:
            warnings.append("no data table found")
        return ParsedFile(
            path=path,
            reader=self.name,
            encoding=decoded.encoding,
            has_bom=decoded.has_bom,
            delimiter=_TAB,
            decimal=decimal,
            lines=tuple(source),
            blocks=tuple(blocks),
            meta=meta,
            warnings=tuple(warnings),
            ambiguities=tuple(ambiguities),
            line_ending=ending,
            source_lines=len(lines),
        )


def _as_issue(line: SourceLine, reason: str) -> SourceLine:
    return SourceLine(line.number, line.raw, LineKind.ISSUE, line.block_id, reason)


def _add_data(
    table: _Table, number: int, raw: str, cells: list[str], source: list[SourceLine]
) -> None:
    table.line_indexes.append(len(source))
    if len(cells) != len(table.columns):
        reason = f"expected {len(table.columns)} fields, found {len(cells)}"
        source.append(SourceLine(number, raw, LineKind.ISSUE, table.name, reason))
        return
    table.rows.append(RawRow(number, tuple(cells)))
    source.append(SourceLine(number, raw, LineKind.DATA, table.name))
