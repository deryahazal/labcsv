"""Generic reader and line accounting (issues #6 and #7)."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from labcsv.lines import LineKind
from labcsv.numbers import parse_number
from labcsv.readers.base import ParsedFile
from labcsv.readers.generic import GenericReader, _meta_pair

DEMO_A = Path(__file__).resolve().parents[1] / "examples" / "demo_a"
MICRO = chr(0xB5)
SUP2 = chr(0xB2)
BS = chr(92)  # backslash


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


def test_duplicate_metadata_key_with_same_value_warns(tmp_path: Path) -> None:
    pf = _read_text(tmp_path, "Sample: A\nSample: A\nt;I\n0;1\n")
    assert pf.meta["Sample"].value == "A"
    assert any("duplicate metadata key" in w for w in pf.warnings)
    assert _kinds(pf)[:2] == ["meta", "meta"]


def test_conflicting_metadata_key_is_an_issue(tmp_path: Path) -> None:
    pf = _read_text(tmp_path, "Sample: A\nSample: B\nt;I\n0;1\n")
    assert pf.meta["Sample"].value == "A"
    assert pf.lines[1].kind is LineKind.ISSUE
    assert (
        pf.lines[1].reason
        == "metadata key 'Sample' repeats with a different value (line 1 is kept)"
    )


@pytest.mark.parametrize(
    ("line", "delimiter", "pair"),
    [
        (
            "File;C:" + BS + "Users" + BS + "run1.csv",
            ";",
            ("File", "C:" + BS + "Users" + BS + "run1.csv"),
        ),
        ("Start time;10:30:00", ";", ("Start time", "10:30:00")),
        ("Reference;Ag/AgCl (KCl: 3 M)", ";", ("Reference", "Ag/AgCl (KCl: 3 M)")),
        ("Operator;Alice;;", ";", ("Operator", "Alice")),
        ("Operator: Alice", ";", ("Operator", "Alice")),
        ("Comment: a;b", ";", ("Comment", "a;b")),
        ("Date = 2026-11-01, 10:00", ",", ("Date", "2026-11-01, 10:00")),
        ("1;2", ";", None),
    ],
)
def test_metadata_splits_at_the_first_separator(
    line: str, delimiter: str, pair: tuple[str, str] | None
) -> None:
    assert _meta_pair(line, delimiter) == pair


def test_path_metadata_keeps_its_key(tmp_path: Path) -> None:
    pf = _read_text(tmp_path, "File;C:" + BS + "data" + BS + "run1.csv\nt;I\n0;1\n")
    assert pf.meta["File"].value == "C:" + BS + "data" + BS + "run1.csv"


def test_numeric_metadata_line_above_the_header(tmp_path: Path) -> None:
    text = (
        "Potential window,-0.5,0.5\nCycles,3,1\nt/s,E/V,I/A\n0.0,0.100,-0.0008\n0.5,0.200,-0.0004\n"
    )
    pf = _read_text(tmp_path, text)
    assert _kinds(pf) == ["meta", "meta", "header", "data", "data"]
    assert pf.block("0").columns == ("t/s", "E/V", "I/A")
    assert pf.meta["Potential window"].value == "-0.5,0.5"
    assert [w for w in pf.warnings if "read as metadata" in w] == [
        "line 1: numeric row above the header read as metadata",
        "line 2: numeric row above the header read as metadata",
    ]


def test_labelled_data_rows_are_not_skipped(tmp_path: Path) -> None:
    """A table whose first column is text keeps its rows when no header follows."""
    pf = _read_text(tmp_path, "sample,E,I\nA,0.1,0.2\nB,0.3,0.4\n")
    assert _kinds(pf) == ["header", "data", "data"]


@pytest.mark.parametrize(
    "text",
    [
        # concatenated export: the header repeats inside the data
        "Sample,t/s,E/V,I/A\nS1,0,3.00,0.10\nS2,1,3.10,0.10\n"
        "Sample,t/s,E/V,I/A\nS3,2,3.20,0.10\nS4,3,3.30,0.10\n",
        # labelled rows and a separator row, no header at the top
        "S1,0,3.00,0.10\nS2,1,3.10,0.10\nSet two,x,y,z\nS3,2,3.20,0.10\n",
        # ISO timestamps in front: the rows after the text row are labelled too
        "2024-01-01T10:00,1,2\n2024-01-01T10:01,2,3\npause,x,y\n2024-01-01T10:02,3,4\n",
    ],
)
def test_labelled_data_rows_are_never_turned_into_metadata(tmp_path: Path, text: str) -> None:
    """The text rows stay in the data, where conversion reports them as not numbers."""
    pf = _read_text(tmp_path, text)
    assert "meta" not in _kinds(pf)
    assert pf.block("0").rows[0].cells[0] in ("S1", "2024-01-01T10:00")
    assert not any("read as metadata" in w for w in pf.warnings)


@pytest.mark.parametrize("missing", ["NaN", "-", "n/a", "inf"])
def test_missing_values_in_the_first_data_row(tmp_path: Path, missing: str) -> None:
    pf = _read_text(tmp_path, f"t/s,E/V,I/A\n0.0,{missing},{missing}\n0.5,0.2,-0.0004\n")
    assert pf.block("0").columns == ("t/s", "E/V", "I/A")
    assert _kinds(pf) == ["header", "data", "data"]
    assert pf.decimal == "."


@pytest.mark.parametrize("unit", ["mV vs. Ag/AgCl", "V vs. Ag/AgCl (3 M KCl)", "[mV vs. SCE]"])
def test_unit_row_with_reference(tmp_path: Path, unit: str) -> None:
    pf = _read_text(tmp_path, f"t;E;I\ns;{unit};mA\n0;1;2\n1;2;3\n")
    assert (pf.block("0").header_line, pf.block("0").unit_line) == (1, 2)
    assert pf.block("0").units == ("s", unit, "mA")


@pytest.mark.parametrize("unit", ["mA/cm2", "mA cm-2", f"{MICRO}A/cm{SUP2}"])
def test_unit_row_with_current_density(tmp_path: Path, unit: str) -> None:
    pf = _read_text(tmp_path, f"t;E;j\ns;V;{unit}\n0;1;2\n1;2;3\n")
    assert pf.block("0").units == ("s", "V", unit)


def test_overlong_field_is_not_called_unbalanced_quotes(tmp_path: Path) -> None:
    pf = _read_text(tmp_path, "t;E;I\n0;1;2\n" + "x" * 140000 + ";1;2\n1;2;3\n")
    assert pf.lines[2].kind is LineKind.ISSUE
    assert pf.lines[2].reason is not None
    assert pf.lines[2].reason.startswith("cannot split row: field larger than field limit")


def test_counts_catch_a_skipped_line(tmp_path: Path) -> None:
    pf = _read_text(tmp_path, "t;I\n0;1\n1;2\n")
    assert pf.counts().is_complete()
    skipped = replace(pf, lines=pf.lines[:-1])
    assert not skipped.counts().is_complete()
    renumbered = replace(pf, lines=(pf.lines[0], pf.lines[2]), source_lines=None)
    assert not renumbered.counts().is_complete()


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
