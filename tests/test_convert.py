"""Conversion engine and file states."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from labcsv.convert import (
    EC_COLUMNS,
    ConversionResult,
    Status,
    convert_parsed,
    write_standard_csv,
)
from labcsv.readers.generic import GenericReader
from labcsv.template import Template, load_template, template_from_dict
from labcsv.units import UNITS

ROOT = Path(__file__).resolve().parents[1]
DEMO_A = ROOT / "examples" / "demo_a"
TEMPLATES = ROOT / "templates"
D = Decimal

DEMO_A_RUNS = [
    ("run1_semicolon.csv", "ec-semicolon-ms-mV-mA.v1.json", [2, 3, 4]),
    ("run2_comma.csv", "ec-comma-s-V-A.v1.json", [2, 3, 4]),
    ("run3_tab.tsv", "ec-tab-unitrow-s-V-uA.v1.json", [3, 4, 5]),
]


def _template(**over: Any) -> Template:
    data: dict[str, Any] = {
        "labcsv_template": 1,
        "id": "t",
        "version": 1,
        "profile": "electrochemistry",
        "signature": {"delimiter": ";", "decimal": ",", "header": ["t/s", "E/V", "I/mA"]},
        "fields": {
            "time_s": {"source": "t/s", "unit": "s"},
            "potential_V": {"source": "E/V", "unit": "V"},
            "current_A": {"source": "I/mA", "unit": "mA"},
        },
    }
    for key, value in over.items():
        if key == "signature":
            data["signature"].update(value)
        else:
            data[key] = value
    return template_from_dict(data)


def _convert(tmp_path: Path, text: str, template: Template, **kw: Any) -> ConversionResult:
    p = tmp_path / "f.csv"
    p.write_bytes(text.encode("utf-8"))
    return convert_parsed(GenericReader().read(p), template, file_id="abc123", **kw)


# --------------------------------------------------------------------------- Demo A


@pytest.mark.parametrize(("name", "template", "lines"), DEMO_A_RUNS)
def test_demo_a_runs_convert(name: str, template: str, lines: list[int]) -> None:
    pf = GenericReader().read(DEMO_A / name)
    r = convert_parsed(pf, load_template(TEMPLATES / template), file_id=name)
    assert r.status is Status.CONVERTED, [p.describe() for p in r.problems]
    assert [p.source_line for p in r.points] == lines
    assert [p.seq for p in r.points] == [0, 1, 2]
    assert r.aux_columns == ()


def test_demo_a_three_spellings_give_identical_values() -> None:
    """Consistency only; the hand-made answer key is checked in test_demo_a.py."""
    results = [
        convert_parsed(
            GenericReader().read(DEMO_A / name), load_template(TEMPLATES / tpl), file_id=name
        )
        for name, tpl, _ in DEMO_A_RUNS
    ]
    tables = [[dict(p.values) for p in r.points] for r in results]
    assert tables[0] == tables[1] == tables[2]
    # different file ids, so the measurements stay distinguishable
    assert len({r.measurement_id("0") for r in results}) == 3


def test_demo_a_run1_against_run2_template_is_drift() -> None:
    pf = GenericReader().read(DEMO_A / "run1_semicolon.csv")
    r = convert_parsed(pf, load_template(TEMPLATES / "ec-comma-s-V-A.v1.json"), file_id="x")
    assert r.status is Status.NEEDS_REVIEW
    assert r.points == ()
    assert {d.key for d in r.drift} >= {"delimiter", "header.missing"}


# --------------------------------------------------------------------------- states


def test_unsupported_without_table(tmp_path: Path) -> None:
    r = _convert(tmp_path, "just text\n", _template())
    assert r.status is Status.UNSUPPORTED
    assert r.problems[0].reason == "no data table found"


def test_empty_cell_is_missing_not_zero(tmp_path: Path) -> None:
    r = _convert(tmp_path, "t/s;E/V;I/mA\n0;0,1;\n1;0,2;0\n", _template())
    assert r.status is Status.CONVERTED
    assert r.points[0].values["current_A"] is None
    assert r.points[1].values["current_A"] == 0
    assert r.missing_cells == 1


def test_unparseable_cell_needs_review(tmp_path: Path) -> None:
    r = _convert(tmp_path, "t/s;E/V;I/mA\n0;0,1;1,5\n1;0,2;OVL\n", _template())
    assert r.status is Status.NEEDS_REVIEW
    assert len(r.problems) == 1
    p = r.problems[0]
    assert (p.line, p.column) == (3, "I/mA")
    assert "line 3, column 'I/mA'" in p.describe()


@pytest.mark.parametrize(
    ("cell", "reason"),
    [
        ("1E9999999999999999999", "exponent out of range"),
        ("-1,5E-9999999999999999999", "exponent out of range"),
        ("0E9999999999999999999", "exponent out of range"),
        ("1E400", "outside the range"),  # would be infinite in a float64 column
        ("1,5E-400", "outside the range"),  # would be zero
    ],
)
@pytest.mark.parametrize("rows", ["0;{};1,5\n1;0,2;3\n", "1;0,2;3\n0;{};1,5\n", "0;{};1,5\n"])
def test_a_value_out_of_range_needs_review(
    tmp_path: Path, rows: str, cell: str, reason: str
) -> None:
    r = _convert(tmp_path, "t/s;E/V;I/mA\n" + rows.format(cell), _template())
    assert r.status is Status.NEEDS_REVIEW
    line = 3 if rows.startswith("1") else 2
    assert [(p.line, p.column) for p in r.problems] == [(line, "E/V")]
    assert reason in r.problems[0].reason
    assert r.points[line - 2].values["potential_V"] is None


def _with_unmapped(
    tmp_path: Path,
    column: list[str],
    values: str = "1.234|2.500|3.750",
    template_decimal: str | None = ".",
    **kw: Any,
) -> ConversionResult:
    """One file whose potentials are ``values`` and whose unmapped column is ``column``."""
    potentials = values.split("|")
    rows = [f"{k};{v};{k};{x}" for k, (v, x) in enumerate(zip(potentials, column, strict=True), 1)]
    t = _template(signature={"decimal": template_decimal, "header": ["t/s", "E/V", "I/mA", "x"]})
    return _convert(tmp_path, "\n".join(["t/s;E/V;I/mA;x", *rows]) + "\n", t, **kw)


@pytest.mark.parametrize(
    ("column", "line"),
    [
        (["0,5", "0,7", "0,9"], 2),
        (["5", "NaN", "1,5E-3"], 4),
        (["7", "12,34", "0.5"], 3),  # both marks in one column
        (["1,234", "0,5", "2"], 3),  # 1,234 is not clear, 0,5 is
        (["1.234,5", "8", "9"], 2),  # dot for thousands, comma as mark
        (["8", "1.234.567", "9"], 3),  # dots for thousands
        (["", "", "1,2"], 4),  # the only entry of the column is a number
    ],
)
def test_other_mark_in_an_unmapped_column_needs_review(
    tmp_path: Path, column: list[str], line: int
) -> None:
    # The potentials 1.234, 2.500 and 3.750 could be 1234, 2500 and 3750.
    r = _with_unmapped(tmp_path, column)
    assert r.status is Status.NEEDS_REVIEW
    assert [(p.line, p.column) for p in r.problems] == [(line, "x")]
    assert f"{column[line - 2]!r} points to the decimal mark ','" in r.problems[0].reason
    assert "'1.234'" in r.problems[0].reason


@pytest.mark.parametrize(
    "column",
    [
        ["0.5", "0.7", "0.9"],
        ["5", "6", "7"],
        ["", "", ""],
        ["1,234", "5,678", "9,000"],  # the commas may separate thousands
        ["1,234.5", "8", "9"],
        ["1,2", "ok", "bad"],  # text column with one number
        ["1,2,3", "4,5,6", "7,8,9"],
        ["24.12.2026", "25.12.2026", "26.12.2026"],
        ["10:30:00,5", "10:30:01,5", "10:30:02,5"],
        ["a 0,5", "b 0,7", "c 0,9"],
    ],
)
def test_unmapped_columns_without_clear_evidence_change_nothing(
    tmp_path: Path, column: list[str]
) -> None:
    r = _with_unmapped(tmp_path, column)
    assert (r.status, r.problems) == (Status.CONVERTED, ())


@pytest.mark.parametrize(
    "values",
    [
        "1.234|0.5|3.750",  # 0.5 has one reading only
        "1.234|2.500|3.750E0",  # an exponent makes the dot a decimal mark
        "1|2|3",  # no separator, nothing to misread
        "||",
    ],
)
def test_converted_values_that_are_not_at_risk(tmp_path: Path, values: str) -> None:
    r = _with_unmapped(tmp_path, ["0,5", "0,7", "0,9"], values, None, decimal=".")
    assert (r.status, r.problems) == (Status.CONVERTED, ())


def test_other_mark_rule_holds_for_both_marks_and_the_option(tmp_path: Path) -> None:
    r = _with_unmapped(tmp_path, ["0.5", "0.7", "0.9"], "1,234|2,500|3,750", ",")
    assert [(p.line, p.column) for p in r.problems] == [(2, "x")]
    r = _with_unmapped(tmp_path, ["0,5", "0,7", "0,9"], template_decimal=None, decimal=".")
    assert (r.decimal_origin, r.status) == ("user", Status.NEEDS_REVIEW)
    assert [(p.line, p.column) for p in r.problems] == [(2, "x")]


def test_an_unmapped_column_may_hold_any_exponent(tmp_path: Path) -> None:
    t = _template(signature={"header": ["t/s", "E/V", "I/mA", "x"]})
    r = _convert(tmp_path, "t/s;E/V;I/mA;x\n0;0,1;1,5;1E9999999999999999999\n", t)
    assert r.status is Status.CONVERTED
    assert r.points[0].aux["x"] == "1E9999999999999999999"


def test_issue_line_is_never_dropped_silently(tmp_path: Path) -> None:
    r = _convert(tmp_path, "t/s;E/V;I/mA\n0;0,1;1\n1;0,2\n2;0,3;3\n", _template())
    assert r.status is Status.NEEDS_REVIEW
    assert r.problems[0].line == 3
    assert [p.source_line for p in r.points] == [2, 4]


def test_reverse_scan_and_repeated_potential_keep_source_order(tmp_path: Path) -> None:
    text = "t/s;E/V;I/mA\n0;0,1;-0,8\n1;0,2;-0,4\n2;0,1;0,2\n3;0,1;0,2\n"
    r = _convert(tmp_path, text, _template())
    assert [p.values["potential_V"] for p in r.points] == [D("0.1"), D("0.2"), D("0.1"), D("0.1")]
    assert [p.seq for p in r.points] == [0, 1, 2, 3]


# --------------------------------------------------------------------------- decimal mark


AMBIGUOUS = "t/s;E/V;I/mA\n0;1;1,234\n1;2;2,500\n"


def test_template_decides_ambiguous_decimal(tmp_path: Path) -> None:
    r = _convert(tmp_path, AMBIGUOUS, _template())
    assert r.status is Status.CONVERTED
    assert (r.decimal, r.decimal_origin) == (",", "template")
    assert r.points[0].values["current_A"] == D("0.001234")


def test_undecided_decimal_makes_ambiguous_cells_problems(tmp_path: Path) -> None:
    r = _convert(tmp_path, AMBIGUOUS, _template(signature={"decimal": None}))
    assert r.status is Status.NEEDS_REVIEW
    assert r.decimal is None
    reasons = [p.describe() for p in r.problems]
    assert "thousands separator (use --decimal)" in reasons[0]
    assert [p.line for p in r.problems[1:]] == [2, 3]
    assert all("decimal mark not decided" in p.reason for p in r.problems[1:])


def test_mixed_decimal_marks_are_not_read_cell_by_cell(tmp_path: Path) -> None:
    """``1.5`` and ``2,5`` in one file: inspect says undecided, so convert must too."""
    text = "t/s;E/V;I/mA\n0;1.5;1\n1;2,5;2\n"
    r = _convert(tmp_path, text, _template(signature={"decimal": None}))
    assert r.status is Status.NEEDS_REVIEW
    assert r.decimal is None
    assert any("single decimal mark" in p.reason for p in r.problems)
    assert {p.line for p in r.problems if "not decided" in p.reason} == {2, 3}
    assert all(p.values["potential_V"] is None for p in r.points)


def test_integer_only_file_needs_no_decimal_mark(tmp_path: Path) -> None:
    r = _convert(tmp_path, "t/s;E/V;I/mA\n0;1;1\n1;2;2\n", _template(signature={"decimal": None}))
    assert r.status is Status.CONVERTED
    assert r.decimal is None


def test_user_decimal_override_is_recorded(tmp_path: Path) -> None:
    r = _convert(tmp_path, AMBIGUOUS, _template(signature={"decimal": None}), decimal=",")
    assert r.status is Status.CONVERTED
    assert (r.decimal, r.decimal_origin) == (",", "user")


# --------------------------------------------------------------------------- conditions


def test_file_value_conflicting_with_template_needs_review(tmp_path: Path) -> None:
    t = _template(conditions={"reference_electrode": {"value": "Ag/AgCl"}})
    r = _convert(tmp_path, "reference_electrode: SCE\nt/s;E/V;I/mA\n0;0,1;1\n", t)
    assert r.status is Status.NEEDS_REVIEW
    assert [c.origin for c in r.conflicts["reference_electrode"]] == ["template", "file"]
    assert r.problems[0].line == 1


def test_file_value_equal_to_template_is_fine(tmp_path: Path) -> None:
    t = _template(conditions={"reference_electrode": {"value": "SCE"}})
    r = _convert(tmp_path, "reference_electrode: SCE\nt/s;E/V;I/mA\n0;0,1;1\n", t)
    assert r.status is Status.CONVERTED
    assert r.conditions["reference_electrode"].origin == "file"


def test_per_file_value_from_user(tmp_path: Path) -> None:
    t = _template(per_file_required=["sample_id"])
    text = "t/s;E/V;I/mA\n0;0,1;1\n"
    missing = _convert(tmp_path, text, t)
    assert missing.status is Status.NEEDS_REVIEW
    assert "--set sample_id" in missing.problems[0].reason
    given_value = _convert(tmp_path, text, t, user_values={"sample_id": "S12"})
    assert given_value.status is Status.CONVERTED
    assert given_value.conditions["sample_id"].value == "S12"
    assert given_value.conditions["sample_id"].origin == "user"


def test_per_file_value_from_the_file(tmp_path: Path) -> None:
    t = _template(per_file_required=["sample_id"])
    r = _convert(tmp_path, "sample_id: S7\nt/s;E/V;I/mA\n0;0,1;1\n", t)
    assert r.status is Status.CONVERTED
    assert (r.conditions["sample_id"].value, r.conditions["sample_id"].origin) == ("S7", "file")


# --------------------------------------------------------------------------- output


def test_aux_columns_are_kept_raw(tmp_path: Path) -> None:
    t = _template(signature={"header": ["t/s", "E/V", "I/mA", "Over"]})
    r = _convert(tmp_path, "t/s;E/V;I/mA;Over\n0;0,1;1;..x..\n", t)
    assert r.aux_columns == ("Over",)
    assert r.points[0].aux == {"Over": "..x.."}


def test_write_standard_csv(tmp_path: Path) -> None:
    t = _template(signature={"header": ["t/s", "E/V", "I/mA", "Note"]})
    r = _convert(tmp_path, "t/s;E/V;I/mA;Note\n0;0,1;-0,5;a,b\n1;0,2;;\n", t)
    out = tmp_path / "out.csv"
    write_standard_csv(r, out)
    assert out.read_bytes().decode("utf-8") == (
        ",".join(EC_COLUMNS) + ",aux__Note\n"
        'abc123:0,abc123,2,0,0,0,0.1,-0.0005,"a,b"\n'
        "abc123:0,abc123,3,0,1,1,0.2,,\n"
    )
    with pytest.raises(FileExistsError):
        write_standard_csv(r, out)


def test_no_standard_csv_for_files_that_need_review(tmp_path: Path) -> None:
    r = _convert(tmp_path, "t/s;E/V;I/mA\n0;0,1;OVL\n", _template())
    with pytest.raises(ValueError, match="needs_review"):
        write_standard_csv(r, tmp_path / "out.csv")


# --------------------------------------------------------------------------- property

units = {q: sorted(UNITS[q]) for q in ("time", "potential", "current")}


@given(
    st.lists(
        st.tuples(*(st.decimals(-(10**6), 10**6, places=4) for _ in range(3))),
        min_size=1,
        max_size=6,
    ),
    st.sampled_from(units["time"]),
    st.sampled_from(units["potential"]),
    st.sampled_from(units["current"]),
)
def test_values_are_source_times_factor(
    tmp_path_factory: pytest.TempPathFactory,
    rows: list[tuple[Decimal, Decimal, Decimal]],
    tu: str,
    pu: str,
    cu: str,
) -> None:
    header = [f"t/{tu}", f"E/{pu}", f"I/{cu}"]
    t = _template(
        signature={"header": header, "decimal": ","},
        fields={
            "time_s": {"source": header[0], "unit": tu},
            "potential_V": {"source": header[1], "unit": pu},
            "current_A": {"source": header[2], "unit": cu},
        },
    )
    lines = [";".join(header)] + [";".join(str(v).replace(".", ",") for v in r) for r in rows]
    result = _convert(tmp_path_factory.mktemp("p"), "\n".join(lines) + "\n", t)
    assert result.status is Status.CONVERTED
    factors = {f.target: f.factor for f in result.fields}
    for k, (point, row) in enumerate(zip(result.points, rows, strict=True)):
        assert point.source_line == k + 2
        assert point.values["time_s"] == row[0] * factors["time_s"]
        assert point.values["potential_V"] == row[1] * factors["potential_V"]
        assert point.values["current_A"] == row[2] * factors["current_A"]
