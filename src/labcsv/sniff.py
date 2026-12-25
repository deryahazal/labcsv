"""Detect encoding, line endings, delimiter, decimal mark, header and unit rows.

Issue #6. Detection is conservative: when the file alone does not decide a
setting, the result is ``None`` plus a human-readable entry in
``ambiguities``. Nothing is guessed silently.

Line numbers in public results are 1-based, as in a text editor.
"""

from __future__ import annotations

import codecs
import csv
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from labcsv.numbers import (
    DECIMAL_MARKS,
    OTHER_MARK,
    DecimalMark,
    NumberOutOfRange,
    NumberParseError,
    all_numbers,
    is_number,
    parse_number,
)

DELIMITERS: tuple[str, ...] = (",", ";", "\t")
DELIMITER_NAMES = {",": "comma", ";": "semicolon", "\t": "tab"}

_NEWLINE = re.compile(r"\r\n|\r|\n")
_ENDING_NAMES = {"\r\n": "CRLF", "\n": "LF", "\r": "CR"}
_NUL = bytes([0])

# Heuristic for telling a unit row ("s;V;mA") from a header row ("t/ms;E/mV;I/mA").
_MICRO = chr(0xB5) + chr(0x3BC)  # MICRO SIGN, GREEK SMALL LETTER MU
_OHM = chr(0x3A9) + chr(0x2126)  # GREEK CAPITAL OMEGA, OHM SIGN
_DEG = chr(0xB0)
_SUP2 = chr(0xB2)  # SUPERSCRIPT TWO, as in cm2
_AREA = rf"(?:[cm]?m(?:2|\^2|{_SUP2}))"
_SIMPLE_UNIT = (
    rf"(?:[pnu{_MICRO}mkM]?(?:s|V|A|Hz|W|C|F|K|g|L|mol|ohm|[{_OHM}])"
    rf"|{_AREA}|nm|min|h|%|{_DEG}C|a\.u\.|au|AU|Abs|#|bits?)"
)
# A unit or a compound unit ("mA/cm2", "mA cm-2"), without brackets.
_UNIT_TOKEN = re.compile(
    rf"{_SIMPLE_UNIT}(?:\s*/\s*{_SIMPLE_UNIT}|\s+[cm]?m\^?-(?:2|{_SUP2}))*",
)
# Only a potential has a reference electrode: "mV vs. Ag/AgCl", not "A vs B".
_POTENTIAL_UNIT = re.compile(rf"[pnu{_MICRO}mk]?V")
_REFERENCE = re.compile(r"(?P<unit>\S+)\s+vs\.?\s*\S")
_BRACKETED = re.compile(r"\[(?P<a>[^\]]*)\]|\((?P<b>[^)]*)\)")
# Cells that stand for a missing value. They neither make a row numeric nor
# make it text, so "0;NaN;NaN" is still a data row, not a header.
_MISSING_TOKENS = frozenset(
    {"nan", "-nan", "+nan", "inf", "-inf", "+inf", "infinity", "-infinity", "+infinity"}
    | {"n/a", "#n/a", "na", "-", "--", "---", "null", "none"}
)


# --------------------------------------------------------------------------- decoding


@dataclass(frozen=True)
class Decoded:
    text: str
    encoding: str
    has_bom: bool
    warnings: tuple[str, ...] = ()


_BOMS: tuple[tuple[bytes, str], ...] = (
    (codecs.BOM_UTF8, "utf-8"),
    (codecs.BOM_UTF16_LE, "utf-16-le"),
    (codecs.BOM_UTF16_BE, "utf-16-be"),
)


CP1252_FALLBACK = "not valid UTF-8; decoded as cp1252"


def decode_bytes(data: bytes) -> Decoded:
    """Decode with BOM, then UTF-8, then cp1252, then latin-1. Fallbacks are warned."""
    for bom, encoding in _BOMS:
        if data.startswith(bom):
            body = data[len(bom) :]
            try:
                return Decoded(body.decode(encoding), encoding, True)
            except UnicodeDecodeError:
                return Decoded(
                    body.decode(encoding, errors="replace"),
                    encoding,
                    True,
                    (f"invalid {encoding} bytes after the BOM were replaced",),
                )

    warnings: list[str] = []
    if _NUL in data:
        warnings.append("contains NUL bytes: binary file or UTF-16 without BOM?")
    try:
        return Decoded(data.decode("utf-8"), "utf-8", False, tuple(warnings))
    except UnicodeDecodeError:
        pass
    try:
        text = data.decode("cp1252")
        warnings.append(CP1252_FALLBACK)
        return Decoded(text, "cp1252", False, tuple(warnings))
    except UnicodeDecodeError:
        warnings.append("not valid UTF-8 or cp1252; decoded as latin-1")
        return Decoded(data.decode("latin-1"), "latin-1", False, tuple(warnings))


def split_lines(text: str) -> tuple[list[str], str]:
    """Split on CRLF, CR or LF only, keeping exact line text.

    Returns the lines and the line-ending style: ``LF``, ``CRLF``, ``CR``,
    ``mixed`` or ``none``. A final line terminator does not start a new line.
    """
    if not text:
        return [], "none"
    endings = set(_NEWLINE.findall(text))
    lines = _NEWLINE.split(text)
    if lines[-1] == "" and endings:
        lines.pop()
    if not endings:
        style = "none"
    elif len(endings) == 1:
        style = _ENDING_NAMES[next(iter(endings))]
    else:
        style = "mixed"
    return lines, style


# --------------------------------------------------------------------------- rows and cells


# Without these characters the CSV rules are a plain split at the delimiter.
# Long lines go to the csv module too, because it limits the field size.
_NEEDS_CSV = re.compile(r'["\r\n\x00]')
_PLAIN_LINE = 10_000


def split_row_checked(line: str, delimiter: str) -> tuple[tuple[str, ...] | None, str | None]:
    """Split one line with CSV quoting rules; ``(None, reason)`` if it cannot be split."""
    if len(line) <= _PLAIN_LINE and line and _NEEDS_CSV.search(line) is None:
        return tuple(line.split(delimiter)), None
    try:
        rows = list(csv.reader([line], delimiter=delimiter, quotechar='"', strict=True))
    except csv.Error as exc:
        message = str(exc)
        if "expected after" in message or "unexpected end of data" in message:
            return None, "unbalanced quotes"
        return None, f"cannot split row: {message}"
    if len(rows) != 1:
        return None, "unbalanced quotes"
    return tuple(rows[0]), None


def split_row(line: str, delimiter: str) -> tuple[str, ...] | None:
    """Split one line with CSV quoting rules; ``None`` if the line cannot be split."""
    return split_row_checked(line, delimiter)[0]


def is_numeric_cell(cell: str) -> bool:
    """True if the cell is a number under at least one decimal-mark reading."""
    return is_number(cell)


def is_missing_token(cell: str) -> bool:
    """``NaN``, ``-``, ``N/A`` and similar stand-ins for a missing value."""
    return cell.strip().casefold() in _MISSING_TOKENS


def _numeric_share(row: Sequence[str]) -> tuple[int, int, int]:
    """(numeric cells, missing-value tokens, non-empty cells)."""
    nonempty = [c for c in row if c.strip()]
    numeric = [is_numeric_cell(c) for c in nonempty]
    missing = sum(not n and is_missing_token(c) for c, n in zip(nonempty, numeric, strict=True))
    return sum(numeric), missing, len(nonempty)


def mostly_numbers(numbers: int, missing: int, filled: int) -> bool:
    """The rule for a numeric row or column: a number, and at most half text."""
    return numbers > 0 and 2 * (numbers + missing) >= filled


def is_numeric_row(row: Sequence[str]) -> bool:
    """At least one numeric cell, and at least half of the non-empty cells numeric.

    Missing-value tokens such as ``NaN`` count with the numbers here.
    """
    return mostly_numbers(*_numeric_share(row))


_HAS_LETTER = re.compile(r"[^\W\d_]")


def _is_label_row(row: Sequence[str]) -> bool:
    """Every non-empty cell is text with a letter: no number, no missing token."""
    cells = [c for c in row if c.strip()]
    return bool(cells) and all(
        _HAS_LETTER.search(c) and not is_numeric_cell(c) and not is_missing_token(c) for c in cells
    )


def _is_unit_cell(cell: str) -> bool:
    text = cell.strip()
    bracketed = _BRACKETED.fullmatch(text)
    if bracketed is not None:
        text = (bracketed["a"] if bracketed["a"] is not None else bracketed["b"]).strip()
    reference = _REFERENCE.match(text)
    if reference is not None:
        return _POTENTIAL_UNIT.fullmatch(reference["unit"]) is not None
    return _UNIT_TOKEN.fullmatch(text) is not None


def looks_like_unit_row(row: Sequence[str]) -> bool:
    cells = [c for c in row if c.strip()]
    return bool(cells) and all(_is_unit_cell(c) for c in cells)


# --------------------------------------------------------------------------- delimiter

_SAMPLE_LINES = 2000


@dataclass(frozen=True)
class _DelimiterScore:
    delimiter: str
    n_fields: int
    support: int  # numeric rows that have n_fields fields
    numeric_fraction: float  # mean share of numeric cells in those rows

    @property
    def key(self) -> tuple[int, float, int]:
        return (self.support, round(self.numeric_fraction, 9), self.n_fields)


def _score(lines: Sequence[str], delimiter: str) -> _DelimiterScore | None:
    numeric_rows: list[tuple[str, ...]] = []
    for line in lines[:_SAMPLE_LINES]:
        if not line.strip():
            continue
        row = split_row(line, delimiter)
        if row is not None and is_numeric_row(row):
            numeric_rows.append(row)
    if not numeric_rows:
        return None
    n_fields, support = max(Counter(len(r) for r in numeric_rows).items(), key=lambda kv: kv[::-1])
    if n_fields < 2:
        return None
    shares = [_numeric_share(r) for r in numeric_rows if len(r) == n_fields]
    fraction = sum(n / max(total, 1) for n, _, total in shares) / len(shares)
    return _DelimiterScore(delimiter, n_fields, support, fraction)


def detect_delimiter(lines: Sequence[str]) -> tuple[str | None, int | None, list[str]]:
    """Return ``(delimiter, n_fields, ambiguities)``."""
    scores = [s for d in DELIMITERS if (s := _score(lines, d)) is not None]
    if not scores:
        return None, None, ["no delimited numeric table found"]
    scores.sort(key=lambda s: s.key, reverse=True)
    if len(scores) > 1 and scores[0].key == scores[1].key:
        a, b = (DELIMITER_NAMES[s.delimiter] for s in scores[:2])
        return None, None, [f"delimiter: {a} and {b} fit the data equally well"]
    return scores[0].delimiter, scores[0].n_fields, []


# --------------------------------------------------------------------------- layout


@dataclass(frozen=True)
class Layout:
    """0-based line indexes of the table parts."""

    header: int | None
    unit: int | None
    data_start: int | None


def _previous_nonblank(lines: Sequence[str], index: int) -> int | None:
    for j in range(index - 1, -1, -1):
        if lines[j].strip():
            return j
    return None


_PREAMBLE_LOOKAHEAD = 200


def _table_row(
    lines: Sequence[str], index: int, delimiter: str, n_fields: int
) -> tuple[str, ...] | None:
    if not lines[index].strip():
        return None
    row = split_row(lines[index], delimiter)
    return row if row is not None and len(row) == n_fields else None


def _next_nonblank(lines: Sequence[str], index: int) -> int | None:
    for j in range(index + 1, len(lines)):
        if lines[j].strip():
            return j
    return None


def _after_numeric_preamble(
    lines: Sequence[str], delimiter: str, n_fields: int, data_start: int
) -> int:
    """Skip ``key,number,number`` metadata rows that sit above the real header.

    ``Potential window,-0.5,0.5`` is numeric enough to look like data. The
    table start moves down only when all of these hold:

    - no text row of the table width sits directly above ``data_start`` (else
      that row is already the header, and labelled rows are data, e.g. a
      ``Sample`` column);
    - the rows from ``data_start`` on are labelled (text first cell) up to a
      pure text row of the table width, the header;
    - below that header (and an optional unit row) comes a numeric row whose
      first cell is not a label.

    Otherwise ``data_start`` stays, and any later header-like row is an issue.
    """
    above = _previous_nonblank(lines, data_start)
    if above is not None and _table_row(lines, above, delimiter, n_fields) is not None:
        return data_start

    def labelled(row: Sequence[str]) -> bool:
        first = row[0].strip()
        return bool(_HAS_LETTER.search(first)) and not is_missing_token(first)

    header = None
    for j in range(data_start, min(len(lines), data_start + _PREAMBLE_LOOKAHEAD)):
        row = _table_row(lines, j, delimiter, n_fields)
        if row is None:
            continue
        if is_numeric_row(row):
            if not labelled(row):
                return data_start  # a real data row: no label in front
            continue
        if _is_label_row(row):
            header = j
        break
    if header is None:
        return data_start
    k = _next_nonblank(lines, header)
    unit = None if k is None else _table_row(lines, k, delimiter, n_fields)
    if k is not None and unit is not None and looks_like_unit_row(unit):
        k = _next_nonblank(lines, k)
    row = None if k is None else _table_row(lines, k, delimiter, n_fields)
    if k is None or row is None or not is_numeric_row(row) or labelled(row):
        return data_start
    return k


def detect_layout(lines: Sequence[str], delimiter: str, n_fields: int) -> Layout:
    """Find the first data row, then the header (and optional unit row) above it."""
    data_start = None
    for i in range(len(lines)):
        row = _table_row(lines, i, delimiter, n_fields)
        if row is not None and is_numeric_row(row):
            data_start = i
            break
    if data_start is None:
        return Layout(None, None, None)
    data_start = _after_numeric_preamble(lines, delimiter, n_fields, data_start)

    def table_text_row(index: int | None) -> tuple[str, ...] | None:
        if index is None:
            return None
        row = split_row(lines[index], delimiter)
        if row is None or len(row) != n_fields or is_numeric_row(row):
            return None
        return row

    above = _previous_nonblank(lines, data_start)
    row = table_text_row(above)
    if row is None:
        return Layout(None, None, data_start)
    if looks_like_unit_row(row):
        above2 = _previous_nonblank(lines, above)  # type: ignore[arg-type]
        if table_text_row(above2) is not None:
            return Layout(above2, above, data_start)
    return Layout(above, None, data_start)


# --------------------------------------------------------------------------- decimal mark


def shows_mark(cell: str) -> bool:
    """The cell is a number that can be read in one way only, so its mark is clear."""
    try:
        parse_number(cell)
    except NumberOutOfRange:
        return True  # the mark is clear even if the value is not usable
    except NumberParseError:
        return False
    return True


def numeric_cells(rows: Sequence[Sequence[str]]) -> list[str]:
    """The number cells of the numeric columns of one table.

    A column is numeric when at least half of its non-empty cells are numbers
    or missing-value tokens. Text cells in such a column (``NaN``, ``n/a``)
    are left out: they say nothing about the decimal mark.
    """
    if not rows:
        return []
    width = max(len(r) for r in rows)
    cells: list[str] = []
    for col in range(width):
        column = [r[col] for r in rows if col < len(r) and r[col].strip()]
        if all_numbers(column):  # the usual case
            cells.extend(column)
            continue
        numbers: list[str] = []
        missing = 0
        for c in column:
            if is_numeric_cell(c):
                numbers.append(c)
            elif is_missing_token(c):
                missing += 1
        if mostly_numbers(len(numbers), missing, len(column)):
            cells.extend(numbers)
    return cells


def detect_decimal(rows: Sequence[Sequence[str]]) -> tuple[DecimalMark | None, list[str]]:
    """Decide the decimal mark from the numeric columns of one table's data rows.

    Returns ``(None, [])`` when no value contains a mark (integers only) and
    ``(None, [reason])`` when the data does not decide it.
    """
    return decide_decimal(numeric_cells(rows))


# Every ambiguity about the decimal mark starts like this.
DECIMAL_AMBIGUITY = "decimal mark: "


def decide_decimal(cells: Sequence[str]) -> tuple[DecimalMark | None, list[str]]:
    """Decide the decimal mark from number cells, e.g. those of several tables.

    Tables must be collected one by one with :func:`numeric_cells`: columns
    are only comparable within a table.
    """
    marked = [c for c in cells if "." in c or "," in c]
    if not marked:
        return None, []
    # A mark fits when every cell is a number and none contains the other mark.
    text = "".join(marked)
    fitting = [m for m in DECIMAL_MARKS if OTHER_MARK[m] not in text]
    if not fitting or not all_numbers(cells):
        return None, [f"{DECIMAL_AMBIGUITY}values do not parse with a single decimal mark"]
    mark = fitting[0]  # exactly one: a cell with a mark fails under the other mark
    if not any(shows_mark(c) for c in marked):
        example = marked[0].strip()
        return None, [
            f"{DECIMAL_AMBIGUITY}every value with a separator (e.g. {example!r}) could also "
            f"use {mark!r} as a thousands separator"
        ]
    return mark, []


# --------------------------------------------------------------------------- whole file


@dataclass(frozen=True)
class Analysis:
    """Everything detected about one file; indexes are 0-based."""

    decoded: Decoded
    lines: tuple[str, ...]
    line_ending: str
    delimiter: str | None
    n_fields: int | None
    layout: Layout
    decimal: DecimalMark | None
    ambiguities: tuple[str, ...]


def analyse(data: bytes) -> Analysis:
    decoded = decode_bytes(data)
    lines, ending = split_lines(decoded.text)
    ambiguities: list[str] = []
    delimiter, n_fields, amb = detect_delimiter(lines)
    ambiguities += amb
    layout = Layout(None, None, None)
    decimal: DecimalMark | None = None
    if delimiter is not None and n_fields is not None:
        layout = detect_layout(lines, delimiter, n_fields)
        if layout.data_start is not None:
            data_rows = [
                row
                for line in lines[layout.data_start :]
                if line.strip()
                and (row := split_row(line, delimiter)) is not None
                and len(row) == n_fields
            ]
            decimal, amb = detect_decimal(data_rows)
            ambiguities += amb
    return Analysis(
        decoded, tuple(lines), ending, delimiter, n_fields, layout, decimal, tuple(ambiguities)
    )


@dataclass(frozen=True)
class SniffResult:
    """Public summary of :func:`analyse`; line numbers are 1-based."""

    encoding: str
    has_bom: bool
    line_ending: str
    delimiter: str | None
    decimal: DecimalMark | None
    n_fields: int | None
    header_line: int | None
    unit_line: int | None
    data_start_line: int | None
    ambiguities: tuple[str, ...]
    warnings: tuple[str, ...]


def _one_based(index: int | None) -> int | None:
    return None if index is None else index + 1


def summarize(a: Analysis) -> SniffResult:
    return SniffResult(
        encoding=a.decoded.encoding,
        has_bom=a.decoded.has_bom,
        line_ending=a.line_ending,
        delimiter=a.delimiter,
        decimal=a.decimal,
        n_fields=a.n_fields,
        header_line=_one_based(a.layout.header),
        unit_line=_one_based(a.layout.unit),
        data_start_line=_one_based(a.layout.data_start),
        ambiguities=a.ambiguities,
        warnings=a.decoded.warnings,
    )


def sniff(path: Path) -> SniffResult:
    """Inspect a text export without converting it."""
    return summarize(analyse(path.read_bytes()))
