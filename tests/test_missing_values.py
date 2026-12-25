"""Missing-value codes declared in a template. Expected values are written by hand."""

from __future__ import annotations

import csv
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

import labcsv
from labcsv.batch import convert_path
from labcsv.cli import main
from labcsv.convert import ConversionResult, Status, convert_parsed, iter_rows
from labcsv.readers import ParsedFile, read_file
from labcsv.template import (
    Template,
    TemplateError,
    load_template,
    save_template,
    template_from_dict,
    template_from_file,
    template_to_dict,
)

ROOT = Path(__file__).resolve().parents[1]
D = Decimal
HEADER = ["t/s", "E/V", "I/mA"]
FIELDS = {
    "time_s": {"source": "t/s", "unit": "s"},
    "potential_V": {"source": "E/V", "unit": "V"},
    "current_A": {"source": "I/mA", "unit": "mA"},
}
SI_FACTORS = [("time_s", "1"), ("potential_V", "1"), ("current_A", "0.001")]


def _template(
    *codes: str, decimal: str | None = ".", header: list[str] = HEADER, delimiter: str = ";"
) -> Template:
    data: dict[str, Any] = {
        "labcsv_template": 1,
        "id": "t",
        "version": 1,
        "profile": "electrochemistry",
        "signature": {"delimiter": delimiter, "decimal": decimal, "header": header},
        "fields": FIELDS,
    }
    if codes:
        data["missing_values"] = list(codes)
    return template_from_dict(data)


def _convert(tmp_path: Path, text: str, template: Template, **kw: Any) -> ConversionResult:
    path = tmp_path / "f.csv"
    path.write_bytes(text.encode("utf-8"))
    return convert_parsed(read_file(path), template, file_id="abc123", **kw)


def _column(r: ConversionResult, target: str) -> list[Decimal | None]:
    return [p.values[target] for p in r.points]


# --------------------------------------------------------------------------- matching

SAMPLE = "t/s;E/V;I/mA\n0.5;0.1;NaN\n1.0;-999;2.5\n1.5;;-999\n2.0; NaN ;-999\n"


def test_codes_are_missing_and_counted_apart_from_empty_cells(tmp_path: Path) -> None:
    r = _convert(tmp_path, SAMPLE, _template("NaN", "-999"))
    assert r.status is Status.CONVERTED
    assert _column(r, "time_s") == [D("0.5"), D("1.0"), D("1.5"), D("2.0")]
    assert _column(r, "potential_V") == [D("0.1"), None, None, None]
    assert _column(r, "current_A") == [None, D("0.0025"), None, None]
    assert r.missing_cells == 1  # only the empty cell on line 4
    assert r.missing_codes == {
        "NaN": {"potential_V": 1, "current_A": 1},
        "-999": {"potential_V": 1, "current_A": 2},
    }
    # every empty value of the output is explained by one of the two counts
    empty = sum(cell == "" for row in iter_rows(r) for cell in row)
    assert empty == 6 == r.missing_cells + sum(sum(n.values()) for n in r.missing_codes.values())


def test_without_the_key_the_same_file_behaves_as_before(tmp_path: Path) -> None:
    r = _convert(tmp_path, SAMPLE, _template())
    assert r.status is Status.NEEDS_REVIEW
    assert [(p.line, p.column) for p in r.problems] == [(2, "I/mA"), (5, "E/V")]  # the NaN cells
    assert _column(r, "potential_V") == [D("0.1"), D("-999"), None, None]
    assert (r.missing_cells, r.missing_codes) == (1, {})


@pytest.mark.parametrize(
    ("cell", "value"),
    [
        ("-999.0", D("-999.0")),
        ("-9.99E+2", D("-999")),
        ("\u2212999", D("-999")),  # U+2212 is another text
        ("-9990", D("-9990")),
        ("999", D("999")),
    ],
)
def test_other_spellings_of_a_code_are_numbers(tmp_path: Path, cell: str, value: Decimal) -> None:
    r = _convert(tmp_path, f"t/s;E/V;I/mA\n0.5;{cell};1.5\n", _template("-999"))
    assert r.status is Status.CONVERTED
    assert r.points[0].values["potential_V"] == value
    assert r.missing_codes == {"-999": {}}


def test_other_spellings_of_a_text_code_need_review(tmp_path: Path) -> None:
    r = _convert(tmp_path, "t/s;E/V;I/mA\n0.5;nan;1.5\n", _template("NaN"))
    assert r.status is Status.NEEDS_REVIEW
    assert [(p.line, p.column) for p in r.problems] == [(2, "E/V")]


def test_unmapped_columns_keep_the_code_as_text(tmp_path: Path) -> None:
    text = "t/s;E/V;I/mA;T/C\n0.5;0.1;1.5;-999\n1.0;-999;2.5;25.0\n"
    r = _convert(tmp_path, text, _template("-999", header=[*HEADER, "T/C"]))
    assert r.status is Status.CONVERTED
    assert [p.aux["T/C"] for p in r.points] == ["-999", "25.0"]
    assert r.missing_codes == {"-999": {"potential_V": 1}}


def test_a_numeric_code_is_reported_where_it_was_used(tmp_path: Path) -> None:
    r = _convert(tmp_path, SAMPLE, _template("NaN", "-999"))
    start = "missing-value code '-999' could also be a reading; taken as missing in "
    assert [w for w in r.warnings if "missing-value code" in w] == [
        start + "1 cell(s) of column 'E/V'",
        start + "2 cell(s) of column 'I/mA'",
    ]


@pytest.mark.parametrize("code", ["1,234.5", "9.999.999", "9,999.99", "-9 999", "9'999"])
def test_a_code_with_thousands_separators_is_reported(tmp_path: Path, code: str) -> None:
    text = f"t/s;E/V;I/mA\n1;{code};0.5\n2;0.25;1.5\n"
    r = _convert(tmp_path, text, _template(code))
    assert r.status is Status.CONVERTED
    assert [w for w in r.warnings if "could also be a reading" in w] == [
        f"missing-value code {code!r} could also be a reading; taken as missing in "
        "1 cell(s) of column 'E/V'"
    ]


@pytest.mark.parametrize("code", ["NaN", "-", "n/a", "OVLD", "00:00", "1.2.3", "2026-12-25"])
def test_a_text_code_gives_no_warning(tmp_path: Path, code: str) -> None:
    text = f"t/s;E/V;I/mA\n1;0.25;0.5\n2;{code};1.5\n"
    r = _convert(tmp_path, text, _template(code))
    assert (r.status, r.warnings) == (Status.CONVERTED, ())


def test_a_code_with_a_huge_exponent(tmp_path: Path) -> None:
    code = "1E9999999999999999999"
    text = f"t/s;E/V;I/mA\n0.5;{code};1.5\n"
    r = _convert(tmp_path, text, _template(code))
    assert r.status is Status.CONVERTED
    assert r.missing_codes == {code: {"potential_V": 1}}
    assert "could also be a reading" in r.warnings[-1]
    assert _convert(tmp_path, text, _template()).status is Status.NEEDS_REVIEW


# --------------------------------------------------------------------------- decimal mark


def test_a_code_with_the_other_mark_does_not_contradict_the_file(tmp_path: Path) -> None:
    text = "t/s;E/V;I/mA\n0.5;-999,0;1.5\n1.0;0.2;-999,0\n"
    before = _convert(tmp_path, text, _template(decimal=None))
    assert before.status is Status.NEEDS_REVIEW
    r = _convert(tmp_path, text, _template("-999,0", decimal=None))
    assert r.status is Status.CONVERTED
    assert (r.decimal, r.decimal_origin, r.ambiguities) == (".", "file", ())
    assert _column(r, "potential_V") == [None, D("0.2")]


def test_a_code_alone_never_decides_the_mark(tmp_path: Path) -> None:
    # 1.234 and 2.500 could be 1234 and 2500; only the code -999.0 shows a dot.
    text = "t/s;E/V;I/mA\n1;1.234;-999.0\n2;2.500;3\n"
    assert _convert(tmp_path, text, _template(decimal=None)).status is Status.CONVERTED
    r = _convert(tmp_path, text, _template("-999.0", decimal=None))
    assert r.status is Status.NEEDS_REVIEW
    assert (r.decimal, len(r.ambiguities)) == (None, 1)
    assert "thousands separator" in r.problems[0].reason


THOUSANDS_LIKE = "t/s;E/V;I/mA\n1;1.234;-999,0\n2;2.500;3\n"


@pytest.mark.parametrize(("in_template", "option"), [(".", None), (None, ".")])
def test_a_code_with_the_other_mark_is_not_hidden_when_the_values_are_ambiguous(
    tmp_path: Path, in_template: str | None, option: str | None
) -> None:
    # The comma of the code is the only sign that 1.234 may mean 1234.
    t = _template("-999.0", "-999,0", decimal=in_template)
    r = _convert(tmp_path, THOUSANDS_LIKE, t, decimal=option)
    assert r.status is Status.NEEDS_REVIEW
    assert [(p.line, p.column) for p in r.problems] == [(2, "I/mA")]
    assert "'-999,0' points to the decimal mark ','" in r.problems[0].reason


@pytest.mark.parametrize(
    ("code", "status"),
    [
        ("-999.0", Status.CONVERTED),  # agrees with the dot
        ("-999", Status.CONVERTED),  # no mark
        ("NaN", Status.CONVERTED),
        ("9 999", Status.CONVERTED),  # no mark
        ("9,999.5", Status.CONVERTED),  # thousands separators, and a dot as mark
        ("9.999,5", Status.NEEDS_REVIEW),
        ("9.999.999", Status.NEEDS_REVIEW),  # here the dot separates thousands
        ("9,999", Status.NEEDS_REVIEW),  # may be 9.999 with a decimal comma
    ],
)
def test_what_a_code_says_about_ambiguous_values(tmp_path: Path, code: str, status: Status) -> None:
    text = THOUSANDS_LIKE.replace("-999,0", code)
    assert _convert(tmp_path, text, _template(code, decimal=".")).status is status


def test_one_clear_value_is_enough_against_the_mark_of_a_code(tmp_path: Path) -> None:
    text = THOUSANDS_LIKE + "3;0.5;4\n"
    r = _convert(tmp_path, text, _template("-999,0", decimal="."))
    assert r.status is Status.CONVERTED
    # The same with the code in an unmapped column, which leaves the file undecided.
    text = "t/s;E/V;I/mA;T/C\n1;1.234;-999,0;-999,0\n2;0.5;3;4\n"
    r = _convert(tmp_path, text, _template("-999,0", decimal=".", header=[*HEADER, "T/C"]))
    assert (r.status, r.decimal_detected) == (Status.CONVERTED, None)
    # Without the clear value 0.5 it needs review.
    r = _convert(
        tmp_path,
        text.replace("0.5", "2.500"),
        _template("-999,0", decimal=".", header=[*HEADER, "T/C"]),
    )
    assert r.status is Status.NEEDS_REVIEW


def test_a_code_is_no_decimal_drift(tmp_path: Path) -> None:
    # Integers only: the comma of the code is the only mark in the file.
    text = "t/s;E/V;I/mA\n1;2;-999,0\n2;3;4\n"
    drifted = _convert(tmp_path, text, _template(decimal="."))
    assert [d.key for d in drifted.drift] == ["decimal"]
    r = _convert(tmp_path, text, _template("-999,0", decimal="."))
    assert r.status is Status.CONVERTED
    assert _column(r, "current_A") == [None, D("0.004")]


def test_a_code_in_an_unmapped_column_still_counts_for_the_mark(tmp_path: Path) -> None:
    text = "t/s;E/V;I/mA;T/C\n0.5;0.1;1.5;-999,0\n"
    t = _template("-999,0", decimal=None, header=[*HEADER, "T/C"])
    r = _convert(tmp_path, text, t)
    assert r.status is Status.NEEDS_REVIEW
    assert "single decimal mark" in r.problems[0].reason


cells = st.sampled_from("0.5|1,5|1.234|1,234|7|-999|-999,0|-999.0| NaN|NaN|nan||x|-".split("|"))


# No deadline: every example writes and reads two files.
@settings(deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(st.lists(st.tuples(cells, cells, cells), max_size=6), st.sampled_from([None, ".", ","]))
# The comma of the code makes ',' the likelier delimiter: the table is another one.
@example([("0.5", "0.5", "-999,0"), ("1,5", "x", "x"), ("1,5", "x", "x")], None)
def test_a_declared_code_acts_like_an_empty_cell(
    tmp_path: Path, rows: list[tuple[str, str, str]], decimal: str | None
) -> None:
    codes = ("NaN", "-999,0")
    path = tmp_path / "f.csv"

    def read(rows: list[tuple[str, ...]]) -> ParsedFile:
        lines = ["t/s;E/V;I/mA", "1;2;3", *(";".join(r) for r in rows)]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return read_file(path)

    def layout(pf: ParsedFile) -> tuple[Any, ...]:
        return pf.delimiter, [(b.columns, b.units, [r.line for r in b.rows]) for b in pf.blocks]

    coded = read(list(rows))
    emptied = read([tuple("" if c.strip() in codes else c for c in r) for r in rows])
    a = convert_parsed(coded, _template(*codes, decimal=decimal), file_id="x")

    # Whatever the layout: a converted file has the written values, codes empty.
    if a.status is Status.CONVERTED:
        written = [("1", "2", "3"), *rows]
        assert [p.source_line for p in a.points] == list(range(2, len(written) + 2))
        for point, row in zip(a.points, written, strict=True):
            for (target, factor), cell in zip(SI_FACTORS, row, strict=True):
                text = cell.strip()
                value = None if text in ("", *codes) else D(text.replace(",", ".")) * D(factor)
                assert point.values[target] == value

    # With the same layout, only the counts tell a code from an empty cell.
    if layout(coded) != layout(emptied):
        return
    b = convert_parsed(emptied, _template(decimal=decimal), file_id="x")
    assert (a.points, a.drift) == (b.points, b.drift)
    # One more difference: a code may point to the other mark for ambiguous values.
    extra = [p for p in a.problems if p not in b.problems]
    assert [p for p in a.problems if p not in extra] == list(b.problems)
    assert len(extra) <= 1 and all("points to the decimal mark" in p.reason for p in extra)
    assert a.status is (Status.NEEDS_REVIEW if extra else b.status)
    assert (a.decimal, a.ambiguities) == (b.decimal, b.ambiguities)
    if not a.drift:
        coded_cells = sum(n for found in a.missing_codes.values() for n in found.values())
        assert a.missing_cells + coded_cells == b.missing_cells
        assert coded_cells == sum(c.strip() in codes for r in rows for c in r)


def test_a_code_can_change_the_delimiter_but_not_a_value(tmp_path: Path) -> None:
    # Split at ',' three lines look numeric, split at ';' only two do.
    text = "t/s;E/V;I/mA\n1;2;3\n0.5;0.5;-999,0\n1,5;x;x\n1,5;x;x\n"
    r = _convert(tmp_path, text, _template("-999,0"))
    assert r.status is Status.NEEDS_REVIEW
    assert r.drift[0].key == "delimiter"
    assert (r.drift[0].expected, r.drift[0].found) == (";", ",")


# --------------------------------------------------------------------------- table layout


def test_codes_in_the_first_data_row(tmp_path: Path) -> None:
    r = _convert(tmp_path, "t/s;E/V;I/mA\n0.5;NaN;-999\n1.0;0.2;3\n", _template("NaN", "-999"))
    assert r.status is Status.CONVERTED
    assert [p.source_line for p in r.points] == [2, 3]


def test_a_row_of_unknown_text_codes_below_the_header_is_never_dropped(tmp_path: Path) -> None:
    # The reader does not know the codes: a first row that is mostly text looks
    # like a header, so the template does not fit. The row is not lost silently.
    text = "t/s;E/V;I/mA\n0.5;OVLD;LOW\n1.0;0.2;3\n"
    r = _convert(tmp_path, text, _template("OVLD", "LOW"))
    assert r.status is Status.NEEDS_REVIEW
    assert "header.missing" in [d.key for d in r.drift]
    # Below a numeric row the same codes are fine.
    text = "t/s;E/V;I/mA\n1.0;0.2;3\n0.5;OVLD;LOW\n"
    r = _convert(tmp_path, text, _template("OVLD", "LOW"))
    assert r.status is Status.CONVERTED
    assert r.missing_codes == {"OVLD": {"potential_V": 1}, "LOW": {"current_A": 1}}


@pytest.mark.parametrize("row", ["NaN;NaN;NaN", "NaN;-;n/a"])
def test_a_first_row_without_any_number_is_not_converted(tmp_path: Path, row: str) -> None:
    text = f"t/s;E/V;I/mA\n{row}\n1;1.5;0.5\n"
    r = _convert(tmp_path, text, _template("NaN", "-", "n/a"))
    assert r.status in (Status.NEEDS_REVIEW, Status.UNSUPPORTED)


GAMRY = (
    "EXPLAIN\nTAG\tCHRONOA\n"
    "OCVCURVE\tTABLE\t1\n\tPt\tT\tVf\n\t#\ts\tV\n\t0\t0.5\t-999,0\n"
    "CURVE\tTABLE\t2\n\tPt\tT\tVf\tIm\n\t#\ts\tV\tA\n"
    "\t0\t0.5\t-999.0\t1.5E-003\n\t1\t1.0\t0.25\t-999.0\n"
)


def test_gamry_codes_count_in_the_selected_table_only(tmp_path: Path) -> None:
    path = tmp_path / "f.dta"
    path.write_bytes(GAMRY.encode())
    pf = read_file(path)
    t = template_from_file(
        pf, template_id="g", version=1, tables="CURVE", decimal=".", missing_values=["-999.0"]
    )
    r = convert_parsed(pf, t, file_id="abc123")
    assert r.status is Status.CONVERTED
    assert [p.values["potential_V"] for p in r.points] == [None, D("0.25")]
    assert [p.values["current_A"] for p in r.points] == [D("0.0015"), None]
    assert r.missing_codes == {"-999.0": {"potential_V": 1, "current_A": 1}}
    # -999,0 in the table that is not converted still contradicts the dot
    assert r.decimal_detected is None


# --------------------------------------------------------------------------- template files


@pytest.mark.parametrize(
    ("codes", "message"),
    [
        ("NaN", "must be a list of strings"),
        ({"NaN": 1}, "must be a list of strings"),
        ([-999], "must be a list of strings"),
        ([None], "must be a list of strings"),
        ([["NaN"]], "must be a list of strings"),
        ([""], "code '' is empty"),
        (["  "], "code '  ' is empty"),
        ([" NaN"], "surrounding whitespace"),
        (["NaN\u00a0"], "surrounding whitespace"),
        (["NaN", "-999", "NaN"], "code 'NaN' is listed more than once"),
        (["0"], "code '0' is zero"),
        (["-0"], "is zero"),
        (["0.0"], "is zero"),
        (["0,000"], "is zero"),
        ([".0"], "is zero"),
        (["\u22120E+00"], "is zero"),
    ],
)
def test_invalid_codes_are_rejected(codes: Any, message: str) -> None:
    data = template_to_dict(_template("x"))
    data["missing_values"] = codes
    with pytest.raises(TemplateError) as exc:
        template_from_dict(data)
    assert len(exc.value.problems) == 1
    assert message in exc.value.problems[0]


@pytest.mark.parametrize("code", ["-999", "9999", "1E30", "-", "---", ".", "n/a", "00:00", "0.01"])
def test_valid_codes(code: str) -> None:
    assert _template(code).missing_values == (code,)


def test_one_string_is_not_a_list_of_codes(tmp_path: Path) -> None:
    path = tmp_path / "f.csv"
    path.write_bytes(SAMPLE.encode())
    mapping = {target: f["source"] for target, f in FIELDS.items()}
    with pytest.raises(TemplateError, match="must be a list of strings"):
        template_from_file(
            read_file(path), template_id="t", version=1, mapping=mapping, missing_values="-9"
        )


def test_the_key_is_written_only_when_used(tmp_path: Path) -> None:
    assert "missing_values" not in template_to_dict(_template())
    empty = template_to_dict(_template()) | {"missing_values": []}
    assert template_from_dict(empty) == _template()
    path = save_template(_template("NaN", "-999"), tmp_path)
    assert json.loads(path.read_text(encoding="utf-8"))["missing_values"] == ["NaN", "-999"]
    assert load_template(path) == _template("NaN", "-999")


# --------------------------------------------------------------------------- outputs


def test_output_and_provenance(tmp_path: Path) -> None:
    source = tmp_path / "in"
    source.mkdir()
    (source / "a.csv").write_bytes(SAMPLE.encode())
    (source / "b.csv").write_bytes(b"t/s;E/V\n0.5;NaN\n1.0;0.5\n")  # a column is missing
    convert_path(source, _template("NaN", "-999", "n/a"), tmp_path / "out")
    with (tmp_path / "out" / "a.csv").open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert [r["potential_V"] for r in rows] == ["0.1", "", "", ""]
    record = json.loads((tmp_path / "out" / "a.provenance.json").read_text(encoding="utf-8"))
    assert record["missing_cells"] == 1
    assert record["missing_codes"] == {
        "NaN": {"potential_V": 1, "current_A": 1},
        "-999": {"potential_V": 1, "current_A": 2},
        "n/a": {},
    }
    # nothing was read from a file the template does not fit
    drifted = json.loads((tmp_path / "out" / "b.provenance.json").read_text(encoding="utf-8"))
    assert (drifted["status"], drifted["missing_codes"]) == ("needs_review", {})


def test_provenance_of_other_templates_has_no_new_key(tmp_path: Path) -> None:
    source = tmp_path / "a.csv"
    source.write_bytes(b"t/s;E/V;I/mA\n0.5;0.1;\n")
    record = labcsv.convert(source, _template()).provenance()
    assert record["missing_cells"] == 1
    assert "missing_codes" not in record


def test_provenance_shows_the_mark_without_the_codes(tmp_path: Path) -> None:
    source = tmp_path / "a.csv"
    source.write_bytes(b"t/s;E/V;I/mA\n0.5;-999,0;1.5\n")
    record = labcsv.convert(source, _template("-999,0", decimal=None)).provenance()
    assert record["source"]["decimal_detected"] == "."
    assert record["decimal_used"] == {"mark": ".", "origin": "file"}
    assert record["ambiguities"] == []


def test_python_interface(tmp_path: Path) -> None:
    source = tmp_path / "a.csv"
    source.write_bytes(SAMPLE.encode())
    result = labcsv.convert(source, _template("NaN", "-999"))
    assert result.ok
    assert [r["potential_V"] for r in result.rows()] == [D("0.1"), None, None, None]
    assert "'-999' could also be a reading" in result.report()


def test_convert_shows_the_number_of_warnings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source, tpl = tmp_path / "in", str(save_template(_template("NaN", "-999"), tmp_path))
    source.mkdir()
    (source / "a.csv").write_bytes(b"t/s;E/V;I/mA\n0.5;0.1;NaN\n")
    argv = ["convert", str(source), "--template", tpl, "--out"]
    assert main([*argv, str(tmp_path / "o1")]) == 0
    out = capsys.readouterr().out
    assert "-> a.csv (1 points)\n" in out
    assert " warning" not in out and "warnings:" not in out

    (source / "b.csv").write_bytes(b"t/s;E/V;I/mA\n0.5;-999;1.5\n")  # -999 in one column
    (source / "c.csv").write_bytes(b"t/s;E/V;I/mA\n0.5;-999;-999\n1.0;0.1;2\n")  # in two
    assert main([*argv, str(tmp_path / "o2")]) == 0  # warnings do not change the exit code
    out = capsys.readouterr().out
    assert "-> a.csv (1 points)\n" in out
    assert "-> b.csv (1 points, 1 warning)\n" in out
    assert "-> c.csv (2 points, 2 warnings)\n" in out
    last = 'warnings: listed under "warnings" in the *.provenance.json files'
    assert out.splitlines()[-1] == last
    for name, n in (("a", 0), ("b", 1), ("c", 2)):
        path = tmp_path / "o2" / f"{name}.provenance.json"
        assert len(json.loads(path.read_text(encoding="utf-8"))["warnings"]) == n
    summary = (tmp_path / "o2" / "summary.csv").read_text(encoding="utf-8")
    assert summary.splitlines()[0] == (
        "source,status,reader,template,points,problems,first_problem,output,provenance"
    )


def test_convert_counts_warnings_of_converted_files_only(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The line of a file that needs review shows its first problem instead.
    source, tpl = tmp_path / "a.csv", str(save_template(_template("-999"), tmp_path))
    source.write_bytes(b"t/s;E/V;I/mA\n0.5;-999;x\n1.0;0.1;2\n")
    argv = ["convert", str(source), "--template", tpl, "--out", str(tmp_path / "out")]
    assert main(argv) == 1
    out = capsys.readouterr().out
    assert "needs_review" in out
    assert " warning" not in out and "warnings:" not in out


def test_the_warning_count_shows_no_masked_value(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The repeated line is a warning; the operator is masked by --redact.
    source, tpl = tmp_path / "a.csv", str(save_template(_template("-999"), tmp_path))
    source.write_bytes(
        b"Operator: Jane Doe\nOperator: Jane Doe\nt/s;E/V;I/mA\n0.5;-999;1.5\n1.0;0.1;2\n"
    )
    out_dir = tmp_path / "out"
    argv = ["convert", str(source), "--template", tpl, "--out", str(out_dir), "--redact"]
    assert main(argv) == 0
    shown = capsys.readouterr()
    assert "(2 points, 2 warnings)" in shown.out
    written = (out_dir / "a.provenance.json").read_text(encoding="utf-8")
    assert "Jane" not in shown.out + shown.err + written


# --------------------------------------------------------------------------- make-template


def _make(source: Path, target: Path, *extra: str) -> int:
    maps = ["--map", "time_s=t/s", "--map", "potential_V=E/V", "--map", "current_A=I/mA"]
    return main(["make-template", str(source), *maps, *extra, "--out", str(target)])


def test_make_template_records_the_codes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source, target = tmp_path / "a.csv", tmp_path / "t.v1.json"
    source.write_bytes(b"t/s;E/V;I/mA\n0.5;-999,0;1.5\n1.0;NaN;NaN\n")
    assert _make(source, target, "--missing=-999,0", "--missing", "NaN", "--missing=n/a") == 0
    t = load_template(target)
    assert t.missing_values == ("-999,0", "NaN", "n/a")
    assert t.signature.decimal == "."  # the comma of the code does not count
    out = capsys.readouterr().out
    assert "missing value '-999,0': 1 cell(s)" in out
    assert "missing value 'NaN': 2 cell(s)" in out
    assert "missing value 'n/a': 0 cell(s)" in out


def test_make_template_rejects_a_bad_code(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source, target = tmp_path / "a.csv", tmp_path / "t.v1.json"
    source.write_bytes(SAMPLE.encode())
    assert _make(source, target, "--missing=0") == 2
    assert "code '0' is zero" in capsys.readouterr().err
    assert not target.exists()
