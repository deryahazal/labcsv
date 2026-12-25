"""Gamry DTA reader (issues #11, #12) and Demo B.

Expected values are read by hand from the fixture text (see the NOTICE file
in tests/fixtures/gamry_parser), not from LabCSV output.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

import labcsv
from labcsv.batch import convert_path
from labcsv.convert import ConversionResult, Status, convert_parsed
from labcsv.lines import LineKind
from labcsv.readers import ParsedFile, choose_reader, read_file
from labcsv.readers.gamry_dta import GamryDtaReader
from labcsv.readers.generic import GenericReader
from labcsv.template import TemplateError, load_template, template_from_dict, template_from_file

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures" / "gamry_parser"
TEMPLATES = ROOT / "templates"
D = Decimal

GAMRY_COLUMNS = ("Pt", "T", "Vf", "Im", "Vu", "Sig", "Ach", "IERange", "Over")
GAMRY_UNITS = ("#", "s", "V vs. Ref.", "A", "V", "V", "V", "#", "bits")


def _convert(name: str, template: str) -> tuple[ParsedFile, ConversionResult]:
    pf = read_file(FIX / name)
    return pf, convert_parsed(pf, load_template(TEMPLATES / template), file_id=name)


# --------------------------------------------------------------------------- reader


@pytest.mark.parametrize("name", ["chronoa_data.dta", "chronoa_de_data.dta", "cv_data.dta"])
def test_gamry_files_are_recognised(name: str) -> None:
    assert isinstance(choose_reader(FIX / name), GamryDtaReader)


def test_csv_files_go_to_the_generic_reader() -> None:
    assert isinstance(choose_reader(ROOT / "examples" / "demo_a" / "run2_comma.csv"), GenericReader)


def test_chronoa_structure() -> None:
    pf = read_file(FIX / "chronoa_data.dta")
    (block,) = pf.blocks
    assert block.id == "CURVE"
    assert block.declared_rows == 5258
    assert len(block.rows) == 10
    assert (block.header_line, block.unit_line) == (65, 66)
    assert block.columns == GAMRY_COLUMNS
    assert block.units == GAMRY_UNITS
    assert pf.decimal == "."
    assert pf.delimiter == "\t"

    kinds = {ln.number: ln.kind for ln in pf.lines}
    assert kinds[1] is LineKind.META  # EXPLAIN
    assert kinds[7] is LineKind.META  # note text (empty) after NOTES ... 1
    assert kinds[64] is LineKind.HEADER  # CURVE TABLE 5258
    assert kinds[67] is LineKind.DATA
    counts = pf.counts()
    assert (counts.total, counts.header, counts.data, counts.issue) == (76, 3, 10, 0)
    assert counts.is_complete()


def test_chronoa_metadata_keeps_source_lines() -> None:
    pf = read_file(FIX / "chronoa_data.dta")
    assert (pf.meta["TAG"].value, pf.meta["TAG"].line) == ("CHRONOA", 2)
    assert (pf.meta["DATE"].value, pf.meta["DATE"].line) == ("3/10/2019", 4)
    assert pf.meta["PSTATSERIALNO"].value == "00000"


def test_comma_export_is_detected() -> None:
    assert read_file(FIX / "chronoa_de_data.dta").decimal == ","


def test_cv_has_five_tables_with_continuing_pt() -> None:
    pf = read_file(FIX / "cv_data.dta")
    assert [b.id for b in pf.blocks] == ["CURVE1", "CURVE2", "CURVE3", "CURVE4", "CURVE5"]
    assert all(b.declared_rows is None and len(b.rows) == 10 for b in pf.blocks)
    assert [b.header_line for b in pf.blocks] == [21, 34, 47, 60, 73]
    pts = [r.cells[0] for b in pf.blocks for r in b.rows]
    assert pts == [str(k) for k in range(50)]
    assert pf.meta["TAG"].value == "CV"
    assert pf.lines[6].kind is LineKind.META  # "<TAB>test-notes-data" note line
    assert pf.counts().issue == 0


def test_wrong_width_row_and_stray_indented_line(tmp_path: Path) -> None:
    text = (
        "EXPLAIN\nTAG\tCV\n\tstray\nCURVE\tTABLE\n\tPt\tT\tIm\n\t#\ts\tA\n"
        "\t0\t0\t1E-3\n\t1\t0.1\n\t2\t0.2\t3E-3\n"
    )
    p = tmp_path / "x.DTA"
    p.write_bytes(text.encode())
    pf = read_file(p)
    issues = {ln.number: ln.reason for ln in pf.lines if ln.kind is LineKind.ISSUE}
    assert issues == {3: "indented line outside a table", 8: "expected 3 fields, found 2"}
    assert [r.line for r in pf.blocks[0].rows] == [7, 9]


def test_table_without_unit_row(tmp_path: Path) -> None:
    p = tmp_path / "x.DTA"
    p.write_bytes(b"EXPLAIN\nCURVE\tTABLE\n\tT\tIm\n\t0\t1E-3\n\t1\t2E-3\n")
    (block,) = read_file(p).blocks
    assert block.units is None
    assert [r.line for r in block.rows] == [4, 5]


def test_cp1252_crlf_file(tmp_path: Path) -> None:
    text = "EXPLAIN\r\nNOTES\tNOTES\t1\t&Notes\r\n5 " + chr(0xB5) + "m Pt\r\nCURVE\tTABLE\r\n"
    text += "\tT\tIm\r\n\ts\tA\r\n\t0\t1,5E-003\r\n"
    p = tmp_path / "x.DTA"
    p.write_bytes(text.encode("cp1252"))
    pf = read_file(p)
    assert (pf.encoding, pf.line_ending, pf.decimal) == ("cp1252", "CRLF", ",")
    assert pf.lines[2].kind is LineKind.META
    assert pf.blocks[0].rows[0].cells == ("0", "1,5E-003")


def _dta(tmp_path: Path, text: str, name: str = "x.DTA") -> Path:
    p = tmp_path / name
    p.write_bytes(text.encode("utf-8"))
    return p


SMALL = "EXPLAIN\nTAG\tCV\nCURVE\tTABLE\n\tPt\tT\n\t#\ts\n\t0\t1\n"


@pytest.mark.parametrize(
    "text",
    [SMALL.replace("\n", "\r"), "\n\n" + SMALL, SMALL.replace("\n", "\r\n")],
    ids=["CR", "leading-blank", "CRLF"],
)
def test_gamry_file_is_recognised_whatever_the_line_endings(tmp_path: Path, text: str) -> None:
    p = _dta(tmp_path, text)
    assert isinstance(choose_reader(p), GamryDtaReader)
    assert [b.id for b in read_file(p).blocks] == ["CURVE"]


def test_cr_only_public_file_reads_like_the_original(tmp_path: Path) -> None:
    original = read_file(FIX / "chronoa_data.dta")
    data = (FIX / "chronoa_data.dta").read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r")
    p = tmp_path / "cr.dta"
    p.write_bytes(data)
    pf = read_file(p)
    assert pf.reader == "gamry_dta"
    assert pf.blocks[0].rows == original.blocks[0].rows


@pytest.mark.parametrize("count", [chr(0xB2), "x", "-1", chr(0x661)])  # ARABIC-INDIC ONE
def test_non_ascii_or_bad_counts_do_not_crash(tmp_path: Path, count: str) -> None:
    text = (
        f"EXPLAIN\nNOTES\tNOTES\t{count}\t&Notes\nCURVE\tTABLE\t{count}\n\tPt\tT\n\t#\ts\n\t0\t1\n"
    )
    pf = read_file(_dta(tmp_path, text))
    assert pf.blocks[0].declared_rows is None
    assert sum("is not a number" in w for w in pf.warnings) == 2


@pytest.mark.parametrize(
    ("open_circuit", "potential", "status"),
    [
        ("0,25", "1.234", Status.NEEDS_REVIEW),
        ("0,25", "0.234", Status.CONVERTED),  # 0.234 shows the dot itself
        ("0.25", "1.234", Status.CONVERTED),
    ],
)
def test_the_other_mark_in_a_table_not_converted(
    tmp_path: Path, open_circuit: str, potential: str, status: Status
) -> None:
    text = (
        f"EXPLAIN\nTAG\tCV\nOCVCURVE\tTABLE\n\tPt\tT\tVf\n\t#\ts\tV\n\t0\t1\t{open_circuit}\n"
        f"CURVE\tTABLE\n\tPt\tT\tVf\tIm\n\t#\ts\tV\tA\n\t0\t1\t{potential}\t2\n"
    )
    pf = read_file(_dta(tmp_path, text))
    t = template_from_file(pf, template_id="t", version=1, tables="CURVE", decimal=".")
    r = convert_parsed(pf, t, file_id="x")
    assert r.status is status
    expected = [(6, "Vf")] if status is Status.NEEDS_REVIEW else []
    assert [(p.line, p.column) for p in r.problems] == expected


COUNTED = (
    "EXPLAIN\nTAG\tCV\nNOTES\tNOTES\t{notes}\t&Notes\nCURVE\tTABLE\t{rows}\n"
    "\tPt\tT\tVf\tIm\n\t#\ts\tV\tA\n\t0\t0.5\t0.25\t1.5E-3\n"
)


@pytest.mark.parametrize("digits", [641, 5000])
def test_a_row_count_too_long_to_read_needs_review(tmp_path: Path, digits: int) -> None:
    # int() refuses such a text, depending on the Python version and its settings.
    count = "9" * digits
    pf = read_file(_dta(tmp_path, COUNTED.format(notes=count, rows=count)))
    assert pf.blocks[0].declared_rows is None
    assert pf.warnings == (f"line 3: NOTES count of {digits} digits is not used",)
    template = template_from_file(pf, template_id="t", version=1)
    r = convert_parsed(pf, template, file_id="x")
    assert r.status is Status.NEEDS_REVIEW
    assert [p.describe() for p in r.problems] == [
        f"line 4: table CURVE declares a row count of {digits} digits, more rows than any file has"
    ]


def test_a_note_count_too_long_to_read_is_a_warning(tmp_path: Path) -> None:
    pf = read_file(_dta(tmp_path, COUNTED.format(notes="9" * 5000, rows=1)))
    r = convert_parsed(pf, template_from_file(pf, template_id="t", version=1), file_id="x")
    assert r.status is Status.CONVERTED
    assert r.points[0].values["current_A"] == D("0.0015")
    assert r.warnings == ("line 3: NOTES count of 5000 digits is not used",)


def test_the_longest_count_that_is_read_is_checked(tmp_path: Path) -> None:
    # 640 digits, zeros in front aside: int() reads these on every version.
    pf = read_file(_dta(tmp_path, COUNTED.format(notes=0, rows="0" * 5000 + "9" * 640)))
    assert pf.blocks[0].declared_rows == 10**640 - 1
    r = convert_parsed(pf, template_from_file(pf, template_id="t", version=1), file_id="x")
    assert r.status is Status.NEEDS_REVIEW
    assert "truncated file?" in r.problems[0].reason


def test_repeated_table_name_needs_review(tmp_path: Path) -> None:
    src = (FIX / "cv_data.dta").read_text(encoding="utf-8")
    pf = read_file(_dta(tmp_path, src.replace("CURVE2\tTABLE", "CURVE1\tTABLE")))
    issues = {ln.number: ln.reason for ln in pf.lines if ln.kind is LineKind.ISSUE}
    assert issues == {33: "table name 'CURVE1' repeats (first at line 20)"}
    template = load_template(TEMPLATES / "gamry-dta-cv.v1.json")
    r = convert_parsed(pf, template, file_id="x")
    assert r.status is Status.NEEDS_REVIEW
    assert any("occurs more than once" in p.reason for p in r.problems)


_FIRST = (
    ("Pt", "T", "Vf", "Im", "Temp"),
    ("#", "s", "V", "A", "C"),
    [("0", "0.5", "0.2", "1E-3", "25.1"), ("1", "1.0", "0.3", "2E-3", "25.2")],
)
_Table = tuple[tuple[str, ...], tuple[str, ...], list[tuple[str, ...]]]


def _two_tables(tmp_path: Path, second: _Table) -> Path:
    text = "EXPLAIN\nTAG\tCV\n"
    for name, (columns, units, rows) in (("CURVE1", _FIRST), ("CURVE2", second)):
        text += f"{name}\tTABLE\t{len(rows)}\n"
        text += "".join("\t" + "\t".join(cells) + "\n" for cells in (columns, units, *rows))
    return _dta(tmp_path, text)


@pytest.mark.parametrize("missing", [None, ["-999"]])
@pytest.mark.parametrize(
    "second",
    [
        # no mapped column "Im"
        (("Pt", "T", "Vf", "Temp"), ("#", "s", "V", "C"), [("0", "0.5", "-999", "25.1")]),
        # no unmapped column "Temp"
        (("Pt", "T", "Vf", "Im"), ("#", "s", "V", "A"), [("0", "0.5", "-999", "1E-3")]),
        # one unmapped column more, with an instrument flag
        ((*_FIRST[0], "Over"), (*_FIRST[1], "bits"), [("0", "0.5", "0.2", "1E-3", "25", "x")]),
        # another unit: 200.5 mV must not become 200.5 V
        (_FIRST[0], ("#", "s", "mV", "A", "C"), [("0", "0.5", "200.5", "1E-3", "25.1")]),
    ],
    ids=["mapped-missing", "aux-missing", "aux-added", "other-unit"],
)
def test_selected_tables_that_differ(
    tmp_path: Path, second: _Table, missing: list[str] | None
) -> None:
    source = _two_tables(tmp_path, second)
    data = {
        "labcsv_template": 1,
        "id": "t",
        "version": 1,
        "profile": "electrochemistry",
        "signature": {
            "delimiter": "\t",
            "decimal": ".",
            "header": list(_FIRST[0]),
            "unit_row": list(_FIRST[1]),
            "blocks": "multiple",
            "tables": "CURVE",
        },
        "fields": {
            "time_s": {"source": "T", "unit": "s"},
            "potential_V": {"source": "Vf", "unit": "V"},
            "current_A": {"source": "Im", "unit": "A"},
        },
    }
    if missing is not None:
        data["missing_values"] = missing
    template = template_from_dict(data)
    # EXPLAIN, TAG, then CURVE1 in lines 3 to 7 and CURVE2 with its header in line 9
    reason = (
        "table CURVE2 has different columns or units than CURVE1; its 1 row(s) are not converted"
    )

    result = labcsv.convert(source, template)
    assert result.status is Status.NEEDS_REVIEW
    assert [(p.line, p.reason) for p in result.problems] == [(9, reason)]
    rows = result.rows(allow_review=True)
    assert [(r["block_id"], r["source_line"], r["potential_V"], r["aux__Temp"]) for r in rows] == [
        ("CURVE1", 6, D("0.2"), "25.1"),
        ("CURVE1", 7, D("0.3"), "25.2"),
    ]

    out = tmp_path / "out"
    (outcome,) = convert_path(source, template, out).outcomes
    assert (outcome.status, outcome.output) == (Status.NEEDS_REVIEW, None)
    assert outcome.problems == (f"line 9: {reason}",)
    record = json.loads((out / "x.provenance.json").read_text(encoding="utf-8"))
    assert record["status"] == "needs_review"
    assert record["problems"] == [{"line": 9, "column": None, "reason": reason}]
    assert record["points"] == 2
    assert [(t["id"], t["selected"], t["read_rows"]) for t in record["tables"]] == [
        ("CURVE1", True, 2),
        ("CURVE2", True, 1),
    ]
    assert record["lines"]["data"] == 3


def test_first_table_empty_and_second_different(tmp_path: Path) -> None:
    """The message names only the table that was to be converted."""
    text = "EXPLAIN\nTAG\tCV\nCURVE1\tTABLE\t0\n\tT\tVf\tIm\n\ts\tV\tA\n"
    text += "CURVE2\tTABLE\t1\n\tT\tVf\n\ts\tV\n\t0.5\t0.2\n"
    pf = read_file(_dta(tmp_path, text))
    assert [b.id for b in pf.blocks] == ["CURVE1", "CURVE2"]
    template = template_from_dict(
        {
            "labcsv_template": 1,
            "id": "t",
            "version": 1,
            "profile": "electrochemistry",
            "signature": {
                "delimiter": "\t",
                "decimal": ".",
                "header": ["T", "Vf", "Im"],
                "unit_row": ["s", "V", "A"],
                "blocks": "multiple",
                "tables": "CURVE",
            },
            "fields": {
                "time_s": {"source": "T", "unit": "s"},
                "potential_V": {"source": "Vf", "unit": "V"},
                "current_A": {"source": "Im", "unit": "A"},
            },
        }
    )
    result = convert_parsed(pf, template, file_id="x")
    assert result.status is Status.NEEDS_REVIEW
    assert [p.reason for p in result.problems] == [
        "table CURVE2 has different columns or units than CURVE1; its 1 row(s) are not converted",
        "no data rows in table CURVE1",
    ]


def test_conflicting_parameter_is_an_issue(tmp_path: Path) -> None:
    text = SMALL.replace("TAG\tCV\n", "TAG\tCV\nIRCOMP\tSELECTOR\t0\nIRCOMP\tSELECTOR\t1\n")
    pf = read_file(_dta(tmp_path, text))
    assert pf.meta["IRCOMP"].value == "0"
    assert pf.lines[3].kind is LineKind.ISSUE
    assert (
        pf.lines[3].reason == "parameter 'IRCOMP' repeats with a different value (line 3 is kept)"
    )


def _cv_with_ocv(tmp_path: Path) -> ParsedFile:
    """cv_data.dta with an open-circuit table in front, as Gamry writes it."""
    ocv = (
        "OCVCURVE\tTABLE\t3\n\tPt\tT\tVf\tVm\tAch\tOver\n\t#\ts\tV vs. Ref.\tV\tV\tbits\n"
        + "".join(f"\t{i}\t0.{i + 1}\t4.9E-001\t4.9E-001\t0\t...........\n" for i in range(3))
    )
    src = (FIX / "cv_data.dta").read_text(encoding="utf-8")
    return read_file(_dta(tmp_path, src.replace("CURVE1\tTABLE\n", ocv + "CURVE1\tTABLE\n")))


def test_ocv_table_does_not_confuse_the_decimal_mark(tmp_path: Path) -> None:
    """OCVCURVE has other columns at the same positions as CURVE."""
    pf = _cv_with_ocv(tmp_path)
    assert (pf.decimal, pf.ambiguities) == (".", ())
    r = convert_parsed(pf, load_template(TEMPLATES / "gamry-dta-cv.v1.json"), file_id="x")
    assert r.status is Status.CONVERTED


def test_make_template_asks_for_tables_when_columns_differ(tmp_path: Path) -> None:
    pf = _cv_with_ocv(tmp_path)
    with pytest.raises(TemplateError, match="choose the tables to convert with --tables"):
        template_from_file(pf, template_id="x", version=1)
    with pytest.raises(TemplateError, match="table OCVCURVE has no column Im"):
        template_from_file(pf, template_id="x", version=1, tables="OCVCURVE")
    t = template_from_file(pf, template_id="x", version=1, tables="CURVE")
    assert (t.signature.tables, t.signature.blocks) == ("CURVE", "multiple")


# --------------------------------------------------------------------------- Demo B


def test_demo_b_line_67_differs_line_68_matches() -> None:
    """The plan's Demo B, values read from the fixture text by hand."""
    _, dot = _convert("chronoa_data.dta", "gamry-dta-chronoa.v1.json")
    _, de = _convert("chronoa_de_data.dta", "gamry-dta-chronoa.v1.json")
    by_line_dot = {p.source_line: p.values for p in dot.points}
    by_line_de = {p.source_line: p.values for p in de.points}

    # line 67: the two exports differ on purpose
    assert by_line_dot[67]["current_A"] == D("-2.34197E-8")
    assert by_line_de[67]["current_A"] == D("-2.00000E-8")
    assert by_line_dot[67]["potential_V"] == D("-5.40000E-4")
    assert by_line_de[67]["potential_V"] == D("-5.00000E-4")

    # line 68: identical, 30 s
    for values in (by_line_dot[68], by_line_de[68]):
        assert values["time_s"] == D(30)
        assert values["current_A"] == D("1.40441E-8")
        assert values["potential_V"] == D("4.99669E-1")

    # every other line is identical between the two exports
    assert {k: v for k, v in by_line_dot.items() if k != 67} == {
        k: v for k, v in by_line_de.items() if k != 67
    }
    assert (dot.decimal_origin, de.decimal_origin) == ("file", "file")


def test_demo_b_truncation_is_caught() -> None:
    """CURVE TABLE declares 5258 rows; the test excerpt has 10."""
    for name in ("chronoa_data.dta", "chronoa_de_data.dta"):
        _, r = _convert(name, "gamry-dta-chronoa.v1.json")
        assert r.status is Status.NEEDS_REVIEW
        reasons = [p.reason for p in r.problems]
        assert reasons == ["table CURVE declares 5258 rows but 10 were read (truncated file?)"]


def test_cv_converts_all_cycles_in_source_order() -> None:
    _, r = _convert("cv_data.dta", "gamry-dta-cv.v1.json")
    assert r.status is Status.CONVERTED
    points = r.points
    assert len(points) == 50
    assert [p.block_id for p in points[::10]] == ["CURVE1", "CURVE2", "CURVE3", "CURVE4", "CURVE5"]
    assert [p.seq for p in points[:3]] == [0, 1, 2]
    assert points[10].seq == 0  # seq restarts in each table
    assert points[0].source_line == 23
    assert points[0].values == {
        "time_s": D("0.1"),
        "potential_V": D("0.49"),
        "current_A": D("7.80498E-9"),
    }
    assert points[49].values["time_s"] == D("601.1")
    assert points[0].aux["Pt"] == "0" and points[49].aux["Pt"] == "49"
    assert r.aux_columns == ("Pt", "Vu", "Sig", "Ach", "IERange", "Over")


def test_single_table_template_rejects_multi_table_file() -> None:
    _, r = _convert("cv_data.dta", "gamry-dta-chronoa.v1.json")
    assert r.status is Status.NEEDS_REVIEW
    assert [d.key for d in r.drift] == ["blocks"]


def test_unselected_tables_are_reported(tmp_path: Path) -> None:
    text = (
        "EXPLAIN\nOCVCURVE\tTABLE\t1\n\tPt\tT\tVf\n\t#\ts\tV vs. Ref.\n\t0\t0\t0.1\n"
        "CURVE\tTABLE\t1\n"
        "\tPt\tT\tVf\tIm\tVu\tSig\tAch\tIERange\tOver\n"
        "\t#\ts\tV vs. Ref.\tA\tV\tV\tV\t#\tbits\n"
        "\t0\t0\t0.5\t1E-9\t0\t0.5\t0\t6\t...\n"
    )
    p = tmp_path / "x.DTA"
    p.write_bytes(text.encode())
    r = convert_parsed(
        read_file(p), load_template(TEMPLATES / "gamry-dta-chronoa.v1.json"), file_id="x"
    )
    assert r.status is Status.CONVERTED
    assert [p.block_id for p in r.points] == ["CURVE"]
    assert "tables not converted (not selected by template): OCVCURVE" in r.warnings


def test_no_selected_table_is_unsupported(tmp_path: Path) -> None:
    p = tmp_path / "x.DTA"
    p.write_bytes(b"EXPLAIN\nOCVCURVE\tTABLE\n\tT\tVf\n\ts\tV\n\t0\t0.1\n")
    r = convert_parsed(read_file(p), load_template(TEMPLATES / "gamry-dta-cv.v1.json"), file_id="x")
    assert r.status is Status.UNSUPPORTED
    assert "no table named 'CURVE'" in r.problems[0].reason


# --------------------------------------------------------------------------- Over flags


def _cv_with_over(tmp_path: Path, flags: dict[int, str]) -> Path:
    """cv_data.dta with the Over field of the given (1-based) lines replaced."""
    lines = (FIX / "cv_data.dta").read_text(encoding="ascii").split("\n")
    for number, value in flags.items():
        cells = lines[number - 1].split("\t")
        assert cells[-1] == "...........", number
        cells[-1] = value
        lines[number - 1] = "\t".join(cells)
    p = tmp_path / "flagged.DTA"
    p.write_text("\n".join(lines), encoding="ascii", newline="")
    return p


def test_clean_over_column_is_not_flagged() -> None:
    _, r = _convert("cv_data.dta", "gamry-dta-cv.v1.json")
    assert (r.status, r.flagged_points) == (Status.CONVERTED, 0)


def test_flagged_points_need_review(tmp_path: Path) -> None:
    path = _cv_with_over(tmp_path, {25: "..I........", 40: "Q.........."})
    r = convert_parsed(
        read_file(path), load_template(TEMPLATES / "gamry-dta-cv.v1.json"), file_id="x"
    )
    assert r.status is Status.NEEDS_REVIEW
    assert r.flagged_points == 2
    assert [(p.line, p.column) for p in r.problems] == [(25, "Over"), (40, "Over")]
    assert "instrument flag '..I........'" in r.problems[0].reason
    # the points are still computed and keep their raw flag for review
    point = next(p for p in r.points if p.source_line == 25)
    assert point.aux["Over"] == "..I........"
    assert point.values["current_A"] == D("3.79513E-9")


def test_flags_are_only_read_for_gamry_files(tmp_path: Path) -> None:
    p = tmp_path / "x.csv"
    p.write_bytes(b"t/s;E/V;I/mA;Over\n0;0,1;1;X\n")
    t = template_from_dict(
        {
            "labcsv_template": 1,
            "id": "x",
            "version": 1,
            "profile": "electrochemistry",
            "signature": {
                "delimiter": ";",
                "decimal": ",",
                "header": ["t/s", "E/V", "I/mA", "Over"],
            },
            "fields": {
                "potential_V": {"source": "E/V", "unit": "V"},
                "current_A": {"source": "I/mA", "unit": "mA"},
            },
        }
    )
    r = convert_parsed(read_file(p), t, file_id="x")
    assert (r.status, r.flagged_points) == (Status.CONVERTED, 0)
