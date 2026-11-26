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

from dataclasses import dataclass, field
from pathlib import Path

from labcsv.lines import LineKind, SourceLine
from labcsv.readers.base import Block, MetaValue, ParsedFile, RawRow
from labcsv.sniff import decode_bytes, detect_decimal, is_numeric_row, split_lines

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


def _table_start(fields: list[str]) -> tuple[str, int | None] | None:
    if len(fields) >= 2 and fields[0] and fields[1].strip() == "TABLE":
        declared = fields[2].strip() if len(fields) >= 3 else ""
        return fields[0].strip(), int(declared) if declared.isdigit() else None
    return None


class GamryDtaReader:
    name = "gamry_dta"

    def can_read(self, head: str) -> bool:
        first = head.lstrip(chr(0xFEFF)).split("\n", 1)[0].strip()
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
                elif table.phase == "units":
                    table.phase = "data"  # numeric or wrong width: there is no unit row
                    _add_data(table, number, raw, fields[1:], source)
                else:
                    _add_data(table, number, raw, fields[1:], source)
                continue

            if not raw.strip():
                add(number, raw, LineKind.BLANK)
                continue

            close()
            start = _table_start(fields)
            if start is not None:
                if any(b.id == start[0] for b in blocks):
                    warnings.append(f"line {number}: table name {start[0]!r} repeats")
                table = _Table(name=start[0], declared_rows=start[1])
                table.line_indexes.append(len(source))
                add(number, raw, LineKind.HEADER, start[0])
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
                if len(fields) >= 3 and fields[1].strip() == "NOTES" and value.isdigit():
                    notes_left = int(value)
                if key and key != SIGNATURE_LINE:
                    if key in meta:
                        warnings.append(f"line {number}: duplicate parameter {key!r}")
                    else:
                        meta[key] = MetaValue(value, number)
        close()

        if notes_left > 0:
            warnings.append(f"file ends {notes_left} note line(s) early")

        decimal, ambiguities = detect_decimal([r.cells for b in blocks for r in b.rows])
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
