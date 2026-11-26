"""Generic reader and line accounting (issues #6 and #7)."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from labcsv.lines import LineKind
from labcsv.numbers import parse_number
from labcsv.readers.base import ParsedFile
from labcsv.readers.generic import GenericReader

DEMO_A = Path(__file__).resolve().parents[1] / "examples" / "demo_a"
MICRO = chr(0xB5)


def _read_text(tmp_path: Path, text: str, encoding: str = "utf-8") -> ParsedFile:
    p = tmp_path / "f.csv"
    p.write_bytes(text.encode(encoding))
    return GenericReader().read(p)


def _kinds(pf: ParsedFile) -> list[str]:
    return [ln.kind.value for ln in pf.lines]


# --------------------------------------------------------------------------- Demo A


def test_demo_a_run1_cells_keep_source_lines() -> None:
    pf = GenericReader().read(DEMO_A / "run1_semicolon.csv")
    block = pf.block("0")
    assert block.columns == ("t/ms", "E/mV", "I/mA")
    assert block.header_line == 1
    assert [(c.text, c.line) for c in block.column("I/mA") if c] == [
        ("-0,800", 2),
        ("-0,400", 3),
        ("0,200", 4),
    ]
    assert _kinds(pf) == ["header", "data", "data", "data"]
    assert pf.counts().is_complete()


def test_demo_a_run3_unit_row() -> None:
    pf = GenericReader().read(DEMO_A / "run3_tab.tsv")
    block = pf.block("0")
    assert block.columns == ("t", "E", "I")
    assert block.units == ("s", "V", f"{MICRO}A")
    assert (block.header_line, block.unit_line) == (1, 2)
    assert _kinds(pf) == ["header", "header", "data", "data", "data"]


# --------------------------------------------------------------------------- accounting


def test_short_row_in_the_middle_is_an_issue_not_a_split(tmp_path: Path) -> None:
    pf = _read_text(tmp_path, "t;E;I\n0;1;2\n3;4\n5;6;7\n")
    assert _kinds(pf) == ["header", "data", "issue", "data"]
    assert pf.lines[2].reason == "expected 3 fields, found 2"
    assert [r.line for r in pf.block("0").rows] == [2, 4]


def test_unbalanced_quotes_are_an_issue(tmp_path: Path) -> None:
    pf = _read_text(tmp_path, 't,E\n0,1\n"2,3\n4,5\n')
    assert pf.lines[2].kind is LineKind.ISSUE
    assert pf.lines[2].reason == "unbalanced quotes"


def test_preamble_metadata_and_blank_lines(tmp_path: Path) -> None:
    text = "Sample: S12\nReference = Ag/AgCl\n2026-11-01 10:00\n\nt/s;I/mA\n0;1,5\n\n1;2,5\n\n"
    pf = _read_text(tmp_path, text)
    assert _kinds(pf) == [
        "meta",
        "meta",
        "meta",
        "blank",
        "header",
        "data",
        "blank",
        "data",
        "blank",
    ]
    assert {k: (v.value, v.line) for k, v in pf.meta.items()} == {
        "Sample": ("S12", 1),
        "Reference": ("Ag/AgCl", 2),
    }
    assert pf.counts().total == 9
    assert pf.counts().is_complete()


def test_duplicate_metadata_key_keeps_first_and_warns(tmp_path: Path) -> None:
    pf = _read_text(tmp_path, "Sample: A\nSample: B\nt;I\n0;1\n")
    assert pf.meta["Sample"].value == "A"
    assert any("duplicate metadata key" in w for w in pf.warnings)


def test_duplicate_column_names_give_no_block(tmp_path: Path) -> None:
    pf = _read_text(tmp_path, "I;I\n0;1\n")
    assert pf.blocks == ()
    assert any("duplicate column names" in w for w in pf.warnings)


def test_no_table_found(tmp_path: Path) -> None:
    pf = _read_text(tmp_path, "just a note\n\nanother note\n")
    assert pf.blocks == ()
    assert _kinds(pf) == ["meta", "blank", "meta"]
    assert "no data table found" in pf.warnings


def test_no_header_columns_are_named_and_warned(tmp_path: Path) -> None:
    pf = _read_text(tmp_path, "0;1\n2;3\n")
    assert pf.block("0").columns == ("column_1", "column_2")
    assert pf.block("0").header_line is None
    assert any("no header row" in w for w in pf.warnings)


def test_cp1252_file(tmp_path: Path) -> None:
    pf = _read_text(tmp_path, f"t;I\ns;{MICRO}A\n0;1,5\n", encoding="cp1252")
    assert pf.encoding == "cp1252"
    assert pf.block("0").units == ("s", f"{MICRO}A")
    assert "not valid UTF-8; decoded as cp1252" in pf.warnings


def test_crlf_endings_do_not_leak_into_cells(tmp_path: Path) -> None:
    pf = _read_text(tmp_path, "t,E\r\n0.5,1.5\r\n")
    assert pf.line_ending == "CRLF"
    assert pf.block("0").rows[0].cells == ("0.5", "1.5")


# --------------------------------------------------------------------------- property

LAYOUTS = [(",", "."), (";", ","), (";", "."), ("\t", "."), ("\t", ",")]
values = st.decimals(min_value=Decimal("-1e6"), max_value=Decimal("1e6"), allow_nan=False, places=6)


@st.composite
def tables(draw: st.DrawFn) -> tuple[str, str, str, list[list[Decimal]], bool, int, str]:
    delimiter, mark = draw(st.sampled_from(LAYOUTS))
    n_cols = draw(st.integers(2, 4))
    rows = draw(
        st.lists(st.lists(values, min_size=n_cols, max_size=n_cols), min_size=1, max_size=8)
    )
    unit_row = draw(st.booleans())
    preamble = draw(st.integers(0, 2))
    ending = draw(st.sampled_from(["\n", "\r\n"]))
    return delimiter, mark, ending, rows, unit_row, preamble, "sci" if draw(st.booleans()) else "f"


@settings(suppress_health_check=[HealthCheck.function_scoped_fixture], max_examples=150)
@given(tables())
def test_any_simple_table_round_trips(
    tmp_path: Path, case: tuple[str, str, str, list[list[Decimal]], bool, int, str]
) -> None:
    delimiter, mark, ending, rows, unit_row, preamble, style = case
    n_cols = len(rows[0])
    fmt = "E" if style == "sci" else "f"

    lines = [f"Note {k}: x" for k in range(preamble)]
    lines.append(delimiter.join(f"col{k}" for k in range(n_cols)))
    if unit_row:
        lines.append(delimiter.join(["s", "V", "A", "mA"][:n_cols]))
    first_data = len(lines) + 1
    for row in rows:
        lines.append(delimiter.join(format(v, fmt).replace(".", mark) for v in row))
    pf = _read_text(tmp_path, ending.join(lines) + ending)

    assert pf.delimiter == delimiter
    assert pf.decimal in (mark, None)  # None only when the data cannot decide
    assert pf.counts().is_complete()
    assert pf.counts().total == len(lines)
    block = pf.block("0")
    assert block.columns == tuple(f"col{k}" for k in range(n_cols))
    assert (block.unit_line is not None) is unit_row
    for k, (raw_row, expected) in enumerate(zip(block.rows, rows, strict=True)):
        assert raw_row.line == first_data + k
        parsed = [parse_number(c, mark) for c in raw_row.cells]  # type: ignore[arg-type]
        assert parsed == expected
