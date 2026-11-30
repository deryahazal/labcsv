"""Format detection (issue #6). Expected values are written by hand."""

from __future__ import annotations

import codecs
import time
from pathlib import Path

import pytest

from labcsv.sniff import (
    analyse,
    decode_bytes,
    detect_decimal,
    detect_delimiter,
    is_numeric_cell,
    looks_like_unit_row,
    sniff,
    split_lines,
    split_row,
    split_row_checked,
)

DEMO_A = Path(__file__).resolve().parents[1] / "examples" / "demo_a"
MICRO = chr(0xB5)

# --------------------------------------------------------------------------- decoding


def test_decode_utf8() -> None:
    d = decode_bytes(f"I/{MICRO}A\n".encode())
    assert (d.text, d.encoding, d.has_bom, d.warnings) == (f"I/{MICRO}A\n", "utf-8", False, ())


def test_decode_utf8_bom_is_removed_and_recorded() -> None:
    d = decode_bytes(codecs.BOM_UTF8 + b"t;E\n")
    assert (d.text, d.encoding, d.has_bom) == ("t;E\n", "utf-8", True)


def test_decode_utf16_with_bom() -> None:
    d = decode_bytes(codecs.BOM_UTF16_LE + "t\tE\n".encode("utf-16-le"))
    assert (d.text, d.encoding, d.has_bom) == ("t\tE\n", "utf-16-le", True)


def test_decode_cp1252_fallback_is_warned() -> None:
    d = decode_bytes(b"I/" + bytes([0xB5]) + b"A\n")  # micro sign in cp1252
    assert d.text == f"I/{MICRO}A\n"
    assert d.encoding == "cp1252"
    assert d.warnings == ("not valid UTF-8; decoded as cp1252",)


def test_decode_latin1_last_resort() -> None:
    d = decode_bytes(bytes([0x81]))  # undefined in cp1252
    assert d.encoding == "latin-1"
    assert "latin-1" in d.warnings[-1]


def test_decode_warns_on_nul_bytes() -> None:
    assert "NUL" in decode_bytes(b"t" + bytes([0]) + b"E").warnings[0]


# --------------------------------------------------------------------------- lines


@pytest.mark.parametrize(
    ("text", "lines", "style"),
    [
        ("", [], "none"),
        ("a", ["a"], "none"),
        ("a\nb\n", ["a", "b"], "LF"),
        ("a\r\nb\r\n", ["a", "b"], "CRLF"),
        ("a\rb", ["a", "b"], "CR"),
        ("a\r\nb\nc", ["a", "b", "c"], "mixed"),
        ("a\n\n", ["a", ""], "LF"),  # one trailing blank line is a real line
        ("a\x0cb\n", ["a\x0cb"], "LF"),  # form feed is not a line break
    ],
)
def test_split_lines(text: str, lines: list[str], style: str) -> None:
    assert split_lines(text) == (lines, style)


# --------------------------------------------------------------------------- rows and cells


def test_split_row_respects_quotes() -> None:
    assert split_row('a,"b,c",d', ",") == ("a", "b,c", "d")


def test_split_row_unbalanced_quotes() -> None:
    assert split_row('a,"b,c', ",") is None
    assert split_row_checked('a,"b,c', ",") == (None, "unbalanced quotes")


def test_split_row_names_other_csv_errors() -> None:
    row, reason = split_row_checked("x" * 200_000 + ",1", ",")
    assert row is None
    assert reason is not None and "field larger than field limit" in reason


@pytest.mark.parametrize(
    ("cell", "numeric"),
    [("-0,400", True), ("1,234", True), ("5,4E-004", True), ("t/ms", False), ("", False)],
)
def test_is_numeric_cell(cell: str, numeric: bool) -> None:
    assert is_numeric_cell(cell) is numeric


@pytest.mark.parametrize(
    ("row", "unit_like"),
    [
        (("s", "V", f"{MICRO}A"), True),
        (("[s]", "(mV)", "uA"), True),
        (("#", "s", "V vs. Ref.", "A", "bits"), True),  # Gamry unit row
        (("nm", "Abs"), True),
        (("s", "mV vs. Ag/AgCl", "mA"), True),
        (("s", "V vs. Ag/AgCl (3 M KCl)", "A"), True),
        (("s", "[mV vs. SCE]", "nA"), True),
        (("s", "V", "mA/cm2"), True),
        (("s", "V", "mA cm-2"), True),
        (("s", "V", f"{MICRO}A/cm{chr(0xB2)}"), True),
        (("t/ms", "E/mV", "I/mA"), False),
        (("E vs. SCE", "I"), False),
        (("A vs B", "s vs t"), False),  # only a potential has a reference
        (("% vs. control group",), False),
        (("t", "E", "I"), False),
        (("", ""), False),
    ],
)
def test_looks_like_unit_row(row: tuple[str, ...], unit_like: bool) -> None:
    assert looks_like_unit_row(row) is unit_like


def test_unit_row_check_is_fast_on_long_cells() -> None:
    start = time.perf_counter()
    for cell in ("V vs a" + " " * 20_000 + "b", "mA/" * 5_000 + "x", "[" + "s " * 10_000):
        looks_like_unit_row((cell,))
    assert time.perf_counter() - start < 0.5


# --------------------------------------------------------------------------- delimiter


@pytest.mark.parametrize(
    ("lines", "delimiter", "n_fields"),
    [
        (["t/ms;E/mV;I/mA", "0;100;-0,800", "500;200;-0,400"], ";", 3),
        (["t/s,E/V,I/A", "0.0,0.100,-0.000800"], ",", 2 + 1),
        (["t\tE", "0.5\t1,5"], "\t", 2),
        (["1,5;2,5", "3,5;4,5"], ";", 2),  # comma decimal inside semicolon table
        (['"a,b",c', '"1,5",2'], ",", 2),  # quoted comma is not a delimiter
    ],
)
def test_detect_delimiter(lines: list[str], delimiter: str, n_fields: int) -> None:
    assert detect_delimiter(lines) == (delimiter, n_fields, [])


def test_detect_delimiter_without_numeric_table() -> None:
    delimiter, n_fields, ambiguities = detect_delimiter(["name;value", "a;b"])
    assert (delimiter, n_fields) == (None, None)
    assert ambiguities == ["no delimited numeric table found"]


def test_single_column_is_not_a_table() -> None:
    assert detect_delimiter(["1", "2", "3"])[0] is None


# --------------------------------------------------------------------------- decimal


@pytest.mark.parametrize(
    ("rows", "decimal", "ambiguities"),
    [
        ([("0", "100", "-0,800")], ",", []),
        ([("0.0", "0.100")], ".", []),
        ([("0.0E+00", "-8.00E+02")], ".", []),
        ([("1", "2"), ("3", "4")], None, []),  # integers only: nothing to decide
        ([("1.5", "x"), ("2.5", "y")], ".", []),  # text column is ignored
        ([("1.5", "NaN"), ("2.5", "0.5"), ("NaN", "0.25")], ".", []),  # NaN says nothing
        ([("0,5", "-"), ("1,5", "-"), ("2,5", "3,5")], ",", []),
    ],
)
def test_detect_decimal(
    rows: list[tuple[str, ...]], decimal: str | None, ambiguities: list[str]
) -> None:
    assert detect_decimal(rows) == (decimal, ambiguities)


def test_decimal_undecided_when_every_value_could_be_thousands() -> None:
    decimal, ambiguities = detect_decimal([("1,234", "5"), ("2,500", "6")])
    assert decimal is None
    assert "thousands separator" in ambiguities[0]


def test_decimal_undecided_with_mixed_marks() -> None:
    decimal, ambiguities = detect_decimal([("0,5",), ("0.5",)])
    assert decimal is None
    assert "single decimal mark" in ambiguities[0]


def test_one_unambiguous_value_decides_the_mark() -> None:
    assert detect_decimal([("1,234",), ("0,5",)]) == (",", [])


# --------------------------------------------------------------------------- whole files


@pytest.mark.parametrize(
    ("name", "delimiter", "decimal", "header", "unit", "data"),
    [
        ("run1_semicolon.csv", ";", ",", 1, None, 2),
        ("run2_comma.csv", ",", ".", 1, None, 2),
        ("run3_tab.tsv", "\t", ".", 1, 2, 3),
    ],
)
def test_sniff_demo_a(
    name: str, delimiter: str, decimal: str, header: int, unit: int | None, data: int
) -> None:
    r = sniff(DEMO_A / name)
    assert (r.encoding, r.has_bom, r.line_ending) == ("utf-8", False, "LF")
    assert (r.delimiter, r.decimal, r.n_fields) == (delimiter, decimal, 3)
    assert (r.header_line, r.unit_line, r.data_start_line) == (header, unit, data)
    assert r.ambiguities == ()


def test_preamble_and_blank_lines_before_table() -> None:
    text = "Sample: S12\nOperator = X\n\nt/s;I/mA\n\n0;1,5\n1;2,5\n"
    a = analyse(text.encode())
    assert (a.layout.header, a.layout.unit, a.layout.data_start) == (3, None, 5)
    assert (a.delimiter, a.decimal) == (";", ",")


def test_header_that_looks_like_units_without_unit_row() -> None:
    a = analyse(b"V;A\n0,1;0,2\n")
    assert (a.layout.header, a.layout.unit, a.layout.data_start) == (0, None, 1)


def test_no_header() -> None:
    a = analyse(b"0;1\n2;3\n")
    assert (a.layout.header, a.layout.unit, a.layout.data_start) == (None, None, 0)
