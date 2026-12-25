"""BioLogic EC-Lab .mpt reader.

Expected values are read by hand from the fixture text (see the NOTICE file in
tests/fixtures/biologic); the line numbers are those of a text editor. They
are not taken from LabCSV output.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

import labcsv
from labcsv import cli
from labcsv.convert import ConversionResult, Status, convert_parsed
from labcsv.lines import LineKind
from labcsv.readers import ParsedFile, choose_reader, read_file
from labcsv.readers.biologic_mpt import BiologicMptReader
from labcsv.readers.generic import GenericReader
from labcsv.template import (
    Template,
    TemplateError,
    load_template,
    template_from_file,
    template_to_dict,
)

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures" / "biologic"
TEMPLATES = ROOT / "templates"
D = Decimal

CA = FIX / "multiple_techniques_dataset_01_05_CA_C01.mpt"
CA_LOOPS = FIX / "v1150_CA.mpt"
CV = FIX / "2022-09-19 11_27_59 test-21_01_01_CV_C01.mpt"
ZIR = FIX / "multiple_techniques_dataset_01_07_ZIR_C01.mpt"
NO_SIGNATURE = FIX / "RDE_Butyl_ORR.mpt"
CA_TEMPLATE = TEMPLATES / "biologic-mpt-ca.v1.json"
CV_TEMPLATE = TEMPLATES / "biologic-mpt-cv.v1.json"


def _own_template(pf: ParsedFile) -> Template:
    return template_from_file(pf, template_id="x", version=1)


def _convert(path: Path, template: Path | None = None) -> tuple[ParsedFile, ConversionResult]:
    pf = read_file(path)
    t = load_template(template) if template else _own_template(pf)
    return pf, convert_parsed(pf, t, file_id="x")


def _issues(pf: ParsedFile) -> dict[int, str | None]:
    return {ln.number: ln.reason for ln in pf.lines if ln.kind is LineKind.ISSUE}


def _edit(tmp_path: Path, source: Path, *pairs: tuple[str, str]) -> Path:
    """A copy of a fixture with exact text replacements; everything else keeps its bytes."""
    text = source.read_bytes().decode("cp1252")
    for old, new in pairs:
        assert text.count(old) == 1, (old, text.count(old))
        text = text.replace(old, new)
    p = tmp_path / "edited.mpt"
    p.write_bytes(text.encode("cp1252"))
    return p


# --------------------------------------------------------------------------- small files

COLUMNS = ("mode", "error", "time/s", "control/V", "Ewe/V", "I/mA")
ROWS = (
    ("2", "0", "0.0", "0.5", "0.4987", "1.5E-003"),
    ("2", "0", "0.1", "0.5", "0.4991", "-2.5E-003"),
)
PREAMBLE = (
    "",
    "Chronoamperometry / Chronocoulometry",
    "",
    "User : ",
    "Ei (V)              0.500               ",
    "vs.                 Ref                 ",
    "",
)


def _mpt(
    tmp_path: Path,
    *,
    preamble: tuple[str, ...] = PREAMBLE,
    columns: tuple[str, ...] = COLUMNS,
    rows: tuple[tuple[str, ...], ...] = ROWS,
    count: str | None = None,
    signature: str = "EC-Lab ASCII FILE",
    header_tab: str = "\t",
    ending: str = "\r\n",
) -> Path:
    n = count if count is not None else str(len(preamble) + 3)
    lines = [signature, f"Nb header lines : {n:<28}", *preamble, "\t".join(columns) + header_tab]
    lines += ["\t".join(r) for r in rows]
    p = tmp_path / "small.mpt"
    p.write_bytes(ending.join(lines).encode("cp1252"))
    return p


# --------------------------------------------------------------------------- fixtures


def test_fixtures_have_the_documented_bytes() -> None:
    lines = (FIX / "NOTICE").read_text(encoding="utf-8").splitlines()
    pairs = [ln.split("  ", 1) for ln in lines if len(ln.split("  ", 1)[0]) == 64]
    assert len(pairs) == 5
    for digest, name in pairs:
        assert hashlib.sha256((FIX / name).read_bytes()).hexdigest() == digest, name


def test_reader_selection() -> None:
    for path in (CA, CA_LOOPS, CV, ZIR):
        assert isinstance(choose_reader(path), BiologicMptReader)
    assert isinstance(choose_reader(NO_SIGNATURE), GenericReader)


def test_ca_structure() -> None:
    pf = read_file(CA)
    (block,) = pf.blocks
    assert (pf.reader, pf.encoding, pf.line_ending) == ("biologic_mpt", "cp1252", "CRLF")
    assert (pf.delimiter, pf.decimal, pf.warnings) == ("\t", ".", ())
    assert (block.id, block.header_line, block.unit_line) == ("0", 61, None)
    assert block.declared_rows is None  # no loop block
    assert len(block.columns) == 27  # line 61 has 28 fields: the last one is empty
    assert block.columns[7:11] == ("time/s", "control/V", "Ewe/V", "<I>/mA")
    assert block.columns[-1] == "P/W"
    assert [block.rows[0].line, block.rows[-1].line] == [62, 265]
    counts = pf.counts()
    # blank: lines 3, 5 and 60; header: 1, 2 and 61
    assert (counts.total, counts.header, counts.meta, counts.blank) == (265, 3, 55, 3)
    assert (counts.data, counts.issue) == (204, 0)
    assert counts.is_complete()


def test_ca_metadata() -> None:
    meta = read_file(CA).meta
    found = {k: (v.value, v.line) for k, v in meta.items()}
    assert found["Technique"] == ("Chronoamperometry / Chronocoulometry", 4)
    assert found["Run on channel"] == ("1 (SN 5836)", 6)
    assert found["User"] == ("", 7)
    assert found["Ewe ctrl range"] == ("min = -10.00 V, max = 10.00 V", 9)
    assert found["Saved on / File"] == ("multiple_techniques_dataset_01_05_CA_C01.mpr", 16)
    assert found["Saved on / Host"] == ("192.168.1.105", 18)
    assert found["EC-Lab for windows"] == ("v11.27 (software)", 21)
    # 20 characters end inside "Command interpretor ": not a parameter line
    assert found["Command interpretor"] == ("v11.27 (firmware)", 23)
    assert found["Electrode surface area"] == ("0.001 cm" + chr(0xB2), 29)
    assert found["Ns"] == ("0 | 1 | 2", 34)
    assert found["Ei (V)"] == ("0.050 | 1.600 | 0.200", 35)
    assert found["Ei (V) vs."] == ("Ref | Ref | Ref", 36)
    assert found["ti (h:m:s)"] == ("0:00:10.0000 | 0:00:10.0000 | 0:00:10.0000", 37)


def test_ca_values() -> None:
    """The file needs review only because of its flagged points; see the next test."""
    _, r = _convert(CA, CA_TEMPLATE)
    assert r.status is Status.NEEDS_REVIEW
    assert {p.column for p in r.problems} == {"error"}
    by_line = {p.source_line: p for p in r.points}
    assert len(by_line) == 204
    # line 62: 6.005809868421056E+002  4.9797375E-002  -3.640213997266856E-002 mA
    assert by_line[62].values == {
        "time_s": D("600.5809868421056"),
        "potential_V": D("0.049797375"),
        "current_A": D("-0.00003640213997266856"),
    }
    # line 72, first row of the second step: 1.6026148E+000, 2.502283725973355E-001 mA
    assert by_line[72].values["potential_V"] == D("1.6026148")
    assert by_line[72].values["current_A"] == D("0.0002502283725973355")
    # line 265, the last one: 6.295807861095091E+002  2.0026733E-001  -1.001744437708906E-003
    assert by_line[265].values == {
        "time_s": D("629.5807861095091"),
        "potential_V": D("0.20026733"),
        "current_A": D("-0.000001001744437708906"),
    }
    # control/V (set) stays apart from Ewe/V (measured), as source text
    assert by_line[62].aux["control/V"] == "5.0035376E-002"
    assert by_line[72].aux["Ns"] == "1"
    assert [p.seq for p in r.points] == list(range(204))
    assert "cycle number" in r.aux_columns


def test_flagged_points_need_review() -> None:
    """Lines 62, 72, 169 and 170 of the CA file hold a 1 in the column ``error``."""
    _, r = _convert(CA, CA_TEMPLATE)
    assert (r.status, r.flagged_points, r.warnings) == (Status.NEEDS_REVIEW, 4, ())
    reason = "instrument flag '1': EC-Lab set its error flag on this row"
    assert [(p.line, p.column, p.reason) for p in r.problems] == [
        (line, "error", reason) for line in (62, 72, 169, 170)
    ]
    assert [p.source_line for p in r.points if p.aux["error"] == "1"] == [62, 72, 169, 170]


def test_ca_without_flags_converts(tmp_path: Path) -> None:
    """The same file with a 0 in the four flagged cells."""
    lines = CA.read_bytes().split(b"\r\n")
    for number in (62, 72, 169, 170):
        cells = lines[number - 1].split(b"\t")
        assert cells[2] == b"1"
        cells[2] = b"0"
        lines[number - 1] = b"\t".join(cells)
    p = tmp_path / "clean.mpt"
    p.write_bytes(b"\r\n".join(lines))
    _, r = _convert(p, CA_TEMPLATE)
    assert (r.status, r.problems, r.warnings) == (Status.CONVERTED, (), ())
    assert (len(r.points), r.flagged_points) == (204, 0)


def test_cva_with_two_cycles(tmp_path: Path) -> None:
    """A generated file: no public CVA file is in the repository."""
    columns = (*COLUMNS[:-1], "<I>/mA", "cycle number")
    rows = tuple(
        ("2", "0", f"{k}.0", "0.5", f"0.{k}", f"{k}.5E-003", cycle)
        for k, cycle in enumerate(("1.0", "1.0", "2.0", "2.0"))
    )
    preamble = ("", "Cyclic Voltammetry Advanced", "", "User : ", "")
    pf, r = _convert(_mpt(tmp_path, preamble=preamble, columns=columns, rows=rows))
    assert (r.status, r.problems, r.warnings) == (Status.CONVERTED, (), ())
    assert r.conditions["technique"].value == "Cyclic Voltammetry Advanced"
    assert pf.blocks[0].header_line == 8
    assert [
        (p.source_line, p.values["time_s"], p.values["current_A"], p.aux["cycle number"])
        for p in r.points
    ] == [
        (9, D(0), D("0.0000005"), "1.0"),
        (10, D(1), D("0.0000015"), "1.0"),
        (11, D(2), D("0.0000025"), "2.0"),
        (12, D(3), D("0.0000035"), "2.0"),
    ]


def test_ca_with_loops_and_comma() -> None:
    pf, r = _convert(CA_LOOPS)
    assert (pf.decimal, pf.warnings) == (",", ())
    (block,) = pf.blocks
    # line 70: "Loop 3 from point number 60 to 79", counted from 0
    assert (block.declared_rows, len(block.rows)) == (80, 80)
    assert pf.meta["Number of loops"].value == "4"
    assert pf.meta["ti (h:m:s)"].value == "0:00:10,0000"
    assert pf.meta["Loaded Setting File"].value == "NONE"
    assert (r.status, r.warnings) == (Status.CONVERTED, ())
    by_line = {p.source_line: p for p in r.points}
    # line 73: 2,065059947832196E+001  3,4241872E+000  9,693702445496222E-003
    assert by_line[73].values == {
        "time_s": D("20.65059947832196"),
        "potential_V": D("3.4241872"),
        "current_A": D("0.000009693702445496222"),
    }
    # line 152: 6,299353971363016E+002  3,4431317E+000  1,332343220587126E-002
    assert by_line[152].values == {
        "time_s": D("629.9353971363016"),
        "potential_V": D("3.4431317"),
        "current_A": D("0.00001332343220587126"),
    }


def test_cv_values() -> None:
    pf, r = _convert(CV, CV_TEMPLATE)
    assert (r.status, r.warnings, r.flagged_points) == (Status.CONVERTED, (), 0)
    assert (r.decimal, r.decimal_origin) == (",", "file")
    assert pf.blocks[0].header_line == 63
    assert len(r.points) == 1170
    by_line = {p.source_line: p.values for p in r.points}
    # line 64: 0,000000000000000E+000  4,4815823E-002  9,416156448423862E-003
    assert by_line[64] == {
        "time_s": D(0),
        "potential_V": D("0.044815823"),
        "current_A": D("0.000009416156448423862"),
    }
    # line 700: 4,316799890948460E+000  -2,0258194E-001  -4,057970215168699E-002
    assert by_line[700] == {
        "time_s": D("4.316799890948460"),
        "potential_V": D("-0.20258194"),
        "current_A": D("-0.00004057970215168699"),
    }
    # line 1233, the last one: 7,910999800151330E+000  2,3430548E-004  5,771341675426811E-004
    assert by_line[1233] == {
        "time_s": D("7.910999800151330"),
        "potential_V": D("0.00023430548"),
        "current_A": D("0.0000005771341675426811"),
    }


def test_cv_metadata_repeats_without_conflict() -> None:
    """``vs.`` stands on lines 42, 46, 57 and 61 with different values."""
    pf = read_file(CV)
    assert _issues(pf) == {}
    found = {k: (v.value, v.line) for k, v in pf.meta.items() if k.endswith("vs.")}
    assert found == {
        "Ei (V) vs.": ("Eoc", 42),
        "E1 (V) vs.": ("Ref", 46),
        "E2 (V) vs.": ("Ref", 57),
        "Ef (V) vs.": ("Eoc", 61),
    }
    assert pf.meta["Text export / Time format"].value == "Elapsed"


# --------------------------------------------------------------------------- templates


@pytest.mark.parametrize(("source", "path"), [(CA, CA_TEMPLATE), (CV, CV_TEMPLATE)])
def test_templates_are_what_make_template_writes(source: Path, path: Path) -> None:
    """Except for the decimal mark, which is left to each file."""
    saved = load_template(path)
    made = template_from_file(read_file(source), template_id=saved.id, version=1)
    made = replace(made, signature=replace(made.signature, decimal=None))
    assert template_to_dict(made) == template_to_dict(saved)
    assert {f.target: (f.source, f.unit) for f in saved.fields} == {
        "time_s": ("time/s", "s"),
        "potential_V": ("Ewe/V", "V"),
        "current_A": ("<I>/mA", "mA"),
    }


def test_template_records_the_exact_columns() -> None:
    """The two CA files come from different versions and do not share a template."""
    _, r = _convert(CA_LOOPS, CA_TEMPLATE)
    assert r.status is Status.NEEDS_REVIEW
    assert {d.key for d in r.drift} == {"header.missing", "header.unexpected"}
    assert r.drift[0].expected == ["Rcmp/Ohm"]
    assert r.drift[1].found == ["step time/s"]


def test_technique_is_pinned(tmp_path: Path) -> None:
    p = _edit(tmp_path, CV, ("\r\nCyclic Voltammetry\r\n", "\r\nCyclic Voltammetry Advanced\r\n"))
    _, r = _convert(p, CV_TEMPLATE)
    assert r.status is Status.NEEDS_REVIEW
    (problem,) = r.problems
    assert problem.line == 4
    assert problem.reason == (
        "conflicting values for 'technique': template='Cyclic Voltammetry', "
        "file='Cyclic Voltammetry Advanced'"
    )


def test_both_current_columns_need_a_choice(tmp_path: Path) -> None:
    columns = (*COLUMNS, "<I>/mA")
    pf = read_file(_mpt(tmp_path, columns=columns, rows=tuple((*r, "9") for r in ROWS)))
    with pytest.raises(TemplateError, match="has both I/mA and <I>/mA") as caught:
        _own_template(pf)
    assert '--map "current_A=<I>/mA"' in str(caught.value)
    mapping = {"time_s": "time/s", "potential_V": "Ewe/V", "current_A": "<I>/mA"}
    t = template_from_file(pf, template_id="x", version=1, mapping=mapping)
    r = convert_parsed(pf, t, file_id="x")
    assert [p.values["current_A"] for p in r.points] == [D("0.009"), D("0.009")]
    assert r.points[0].aux["I/mA"] == "1.5E-003"


def test_control_potential_is_never_the_default(tmp_path: Path) -> None:
    columns = tuple("Ece/V" if c == "Ewe/V" else c for c in COLUMNS)
    pf = read_file(_mpt(tmp_path, columns=columns))
    with pytest.raises(TemplateError, match=r"no column Ewe/V \(potential_V\);"):
        _own_template(pf)


def test_make_template_command(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "mine.v1.json"
    assert cli.main(["make-template", str(CA_LOOPS), "--out", str(out)]) == 0
    text = capsys.readouterr().out
    assert "pinned technique = 'Chronoamperometry / Chronocoulometry'" in text
    assert "converted" in text
    assert json.loads(out.read_text(encoding="utf-8"))["signature"]["decimal"] == ","


# --------------------------------------------------------------------------- preamble


def test_modify_blocks_and_comments(tmp_path: Path) -> None:
    preamble = (
        "",
        "Cyclic Voltammetry Advanced",
        "",
        "Comments : CE: Pt wire",
        "Comments : second : line",
        "Battery capacity : 5.700 mA.h",
        "Ns                  0                   1                   ",
        "E1 (V)              1.000               1.000               ",
        "vs.                 Ref                 Ref                 ",
        "",
        "Modify on : 05/05/2022 16:10",
        "Ns                  0                   1                   ",
        "E1 (V)                                  1.100               ",
        "vs.                 Ref                 Eoc                 ",
        "",
        "Modify on : 05/05/2022 16:12",
        "Battery capacity : 5.452 mA.h",
        "",
    )
    pf, r = _convert(_mpt(tmp_path, preamble=preamble))
    assert _issues(pf) == {}
    found = {k: (v.value, v.line) for k, v in pf.meta.items()}
    assert found["Comments"] == ("CE: Pt wire", 6)
    assert found["Comments #2"] == ("second : line", 7)
    assert found["E1 (V)"] == ("1.000 | 1.000", 10)
    assert found["Modify on"] == ("05/05/2022 16:10", 13)
    assert found["Modify on / E1 (V)"] == (" | 1.100", 15)  # the first sequence has no value
    assert found["Modify on / E1 (V) vs."] == ("Ref | Eoc", 16)
    assert found["Modify on #2"] == ("05/05/2022 16:12", 18)
    assert found["Modify on #2 / Battery capacity"] == ("5.452 mA.h", 19)
    assert r.status is Status.CONVERTED
    assert r.warnings == (
        "parameters were changed during the run ('Modify on', lines 13, 18); "
        "the parameters listed first do not apply to every point",
    )


def test_a_real_contradiction_is_an_issue(tmp_path: Path) -> None:
    line = "Reference electrode : "
    preamble = (*PREAMBLE[:3], line + "SCE (0.241 V)", line + "NHE (0.000 V)", "")
    pf, r = _convert(_mpt(tmp_path, preamble=preamble))
    reason = "parameter 'Reference electrode' repeats with a different value (line 6 is kept)"
    assert _issues(pf) == {7: reason}
    assert r.status is Status.NEEDS_REVIEW


def test_reference_electrode_stays_metadata(tmp_path: Path) -> None:
    preamble = (*PREAMBLE[:3], "Reference electrode : SCE (0.241 V)", "")
    pf, r = _convert(_mpt(tmp_path, preamble=preamble))
    assert pf.meta["Reference electrode"].value == "SCE (0.241 V)"
    assert set(r.conditions) == {"technique"}


def test_trailing_spaces_may_be_missing(tmp_path: Path) -> None:
    pf = read_file(_mpt(tmp_path, preamble=tuple(ln.rstrip() for ln in PREAMBLE)))
    assert pf.meta["User"].value == ""
    assert (pf.meta["Ei (V)"].value, pf.meta["Ei (V) vs."].value) == ("0.500", "Ref")


def test_values_out_of_their_columns_are_kept_as_text(tmp_path: Path) -> None:
    line = "record              a value that is longer than a column"
    pf = read_file(_mpt(tmp_path, preamble=(*PREAMBLE[:3], line.ljust(60), "")))
    assert pf.meta["record"].value == "a value that is longer than a column"


def test_missing_technique_line_is_a_warning(tmp_path: Path) -> None:
    pf, r = _convert(_mpt(tmp_path, preamble=("", "User : x", "Channel : 1", "")))
    assert "Technique" not in pf.meta
    assert pf.warnings == ("line 4 does not hold the technique name as expected",)
    assert r.status is Status.CONVERTED


def test_preamble_of_three_lines(tmp_path: Path) -> None:
    """Blank, technique, blank: the shortest preamble that names the technique."""
    pf, r = _convert(_mpt(tmp_path, preamble=("", "Cyclic Voltammetry", "")))
    assert (pf.meta["Technique"].value, pf.meta["Technique"].line) == ("Cyclic Voltammetry", 4)
    assert pf.warnings == ()
    assert r.conditions["technique"].value == "Cyclic Voltammetry"


def test_mixed_line_endings_are_a_warning(tmp_path: Path) -> None:
    p = _mpt(tmp_path)
    data = p.read_bytes()
    p.write_bytes(data[: data.rindex(b"\r\n")] + b"\n" + data[data.rindex(b"\r\n") + 2 :])
    pf, r = _convert(p)
    assert (pf.line_ending, pf.warnings) == ("mixed", ("mixed line endings",))
    assert (r.status, len(r.points)) == (Status.CONVERTED, 2)


def test_only_unusual_characters_give_an_encoding_warning(tmp_path: Path) -> None:
    pf = read_file(_edit(tmp_path, CA, ("Electrolyte : ", "Electrolyte : " + chr(0xE9))))
    assert pf.warnings == ("not valid UTF-8; decoded as cp1252",)


# --------------------------------------------------------------------------- header count


def test_three_header_lines_mean_no_preamble(tmp_path: Path) -> None:
    pf, r = _convert(_mpt(tmp_path, preamble=()))
    assert (pf.blocks[0].header_line, dict(pf.meta), pf.warnings) == (3, {}, ())
    assert r.status is Status.CONVERTED
    assert r.points[0].source_line == 4


HEADER_LINE = 10  # of the small file


@pytest.mark.parametrize(
    ("count", "reason", "issue_line"),
    [
        (
            "9",
            "line 9 should be the column header (line 2 gives 9 header lines), but it is blank",
            9,
        ),
        ("8", "but it has no tab-separated column names", 8),
        ("11", "but it holds numbers", 11),
        ("13", "line 2 gives 13 header lines but the file has only 12 lines (truncated file?)", 2),
        ("2", "line 2 gives 2 header lines; the smallest possible number is 3", 2),
        ("0", "the smallest possible number is 3", 2),
        ("-5", "line 2: the number of header lines is not a usable number", 2),
        ("ten", "line 2: the number of header lines is not a usable number", 2),
        ("1" * 5000, "line 2: the number of header lines is not a usable number", 2),
        (chr(0xB2), "line 2: the number of header lines is not a usable number", 2),
        ("", "line 2 does not give the number of header lines", 2),
    ],
)
def test_wrong_header_count(tmp_path: Path, count: str, reason: str, issue_line: int) -> None:
    pf = read_file(_mpt(tmp_path, count=count))
    assert pf.blocks == ()
    assert reason in pf.warnings[0]
    issues = _issues(pf)
    assert issues[issue_line] == pf.warnings[0]
    assert pf.counts().is_complete()
    assert pf.counts().data == 0
    r = convert_parsed(pf, load_template(CA_TEMPLATE), file_id="x")
    assert r.status is Status.UNSUPPORTED
    assert reason in r.problems[0].reason


def test_missing_header_count_line(tmp_path: Path) -> None:
    p = _edit(tmp_path, CA, ("Nb header lines : 61", "Header lines : 61"))
    pf = read_file(p)
    assert pf.blocks == ()
    assert pf.warnings[0].startswith("line 2 does not give the number of header lines")


def test_signature_only(tmp_path: Path) -> None:
    p = tmp_path / "x.mpt"
    p.write_bytes(b"EC-Lab ASCII FILE")
    pf = read_file(p)
    assert pf.blocks == ()
    assert pf.counts().is_complete()


def test_lines_above_the_signature_shift_the_count(tmp_path: Path) -> None:
    p = tmp_path / "x.mpt"
    p.write_bytes(b"\r\n" + CA.read_bytes())
    pf = read_file(p)
    assert (pf.reader, pf.blocks) == ("biologic_mpt", ())
    assert pf.warnings[0].startswith("line 1 is not the EC-Lab signature")
    assert pf.counts().is_complete()


@pytest.mark.parametrize(
    ("columns", "reason"),
    [
        (("time/s", "", "Ewe/V", "I/mA", "a", "b"), "but it has no name for column 2"),
        (("time/s", "Ewe/V", "I/mA", "I/mA", "a", "b"), "but it has duplicate column names"),
    ],
)
def test_unusable_column_names(tmp_path: Path, columns: tuple[str, ...], reason: str) -> None:
    pf = read_file(_mpt(tmp_path, columns=columns))
    assert pf.blocks == ()
    assert reason in pf.warnings[0]


def test_only_one_extra_tab_is_ignored(tmp_path: Path) -> None:
    pf = read_file(_mpt(tmp_path, header_tab="\t\t"))
    assert pf.blocks == ()
    assert "but it has no name for column 7" in pf.warnings[0]


@pytest.mark.parametrize("header_tab", ["", "\t"])
@pytest.mark.parametrize("ending", ["\n", "\r\n", "\r"])
@pytest.mark.parametrize("signature", ["EC-Lab ASCII FILE", "BT-Lab ASCII FILE"])
def test_variants_read_the_same(
    tmp_path: Path, header_tab: str, ending: str, signature: str
) -> None:
    p = _mpt(tmp_path, header_tab=header_tab, ending=ending, signature=signature)
    pf, r = _convert(p)
    assert pf.reader == "biologic_mpt"
    assert pf.blocks[0].columns == COLUMNS
    assert [x.values["current_A"] for x in r.points] == [D("0.0000015"), D("-0.0000025")]


# --------------------------------------------------------------------------- rows


def test_rows_of_wrong_width_are_issues(tmp_path: Path) -> None:
    rows = (ROWS[0], ROWS[1][:-1], (*ROWS[1], ""), ROWS[1])
    pf, r = _convert(_mpt(tmp_path, rows=rows))
    assert _issues(pf) == {12: "expected 6 fields, found 5", 13: "expected 6 fields, found 7"}
    assert [x.line for x in pf.blocks[0].rows] == [11, 14]
    assert r.status is Status.NEEDS_REVIEW


def test_blank_line_and_row_of_empty_cells(tmp_path: Path) -> None:
    empty = ("",) * 6
    pf, r = _convert(_mpt(tmp_path, rows=(ROWS[0], ("",), empty, ROWS[1])))
    assert pf.lines[11].kind is LineKind.BLANK
    assert pf.lines[12].kind is LineKind.DATA
    assert r.missing_cells == 3
    assert r.points[1].values == {"time_s": None, "potential_V": None, "current_A": None}


def test_truncation_shows_against_the_loop_block(tmp_path: Path) -> None:
    data = CA_LOOPS.read_bytes()
    cut = data[: data.rindex(b"\r\n")]  # the last row is gone, the rest is complete
    p = tmp_path / "cut.mpt"
    p.write_bytes(cut)
    pf, r = _convert(p)
    assert _issues(pf) == {}
    assert r.status is Status.NEEDS_REVIEW
    assert [x.describe() for x in r.problems] == [
        "line 72: table 0 declares 80 rows but 79 were read (truncated file?)"
    ]


FULL = "2.502283725973355E-001"


@pytest.mark.parametrize("ending", ["", "\r\n"])
@pytest.mark.parametrize("cut", [1, 2, 4, 5, 8, 21, 22])
@pytest.mark.parametrize("loops", [False, True])
def test_a_cut_inside_the_last_field(tmp_path: Path, loops: bool, cut: int, ending: str) -> None:
    """The row keeps its number of fields, but 2.5E-00 or 2.5 is another current."""
    block = ("Number of loops : 1", "Loop 0 from point number 0 to 4", "")
    rows = tuple(("2", "0", f"{k}.0", "0.5", "0.5", "-" * (k % 2) + FULL) for k in range(5))
    p = _mpt(tmp_path, preamble=(*PREAMBLE, *(block if loops else ())), rows=rows)
    whole = p.read_bytes()
    _, r = _convert(p)
    assert (r.status, len(r.points)) == (Status.CONVERTED, 5)

    p.write_bytes(whole[:-cut] + ending.encode("ascii"))
    pf, r = _convert(p)
    line = 18 if loops else 15
    reason = f"the last field {FULL[:-cut]!r} is shorter than in every row above (truncated file?)"
    assert _issues(pf) == {line: reason}
    assert pf.counts().is_complete()
    assert r.status is Status.NEEDS_REVIEW
    assert [x.values["current_A"] for x in r.points] == [
        D("0.0002502283725973355") * (-1) ** k for k in range(4)
    ]


@pytest.mark.parametrize(
    ("above", "last"),
    [
        (FULL, "XXX"),  # not the start of a number
        (FULL, "-" + FULL),
        ("0.25022", "0.250"),  # numbers of varying length: not recognised, as documented
    ],
)
def test_other_last_fields_are_not_called_cut(tmp_path: Path, above: str, last: str) -> None:
    rows = tuple(("2", "0", "0.1", "0.5", "0.5", x) for x in (above, above, last))
    assert _issues(read_file(_mpt(tmp_path, rows=rows))) == {}


@pytest.mark.parametrize(
    ("old", "new", "line", "reason"),
    [
        ("number 40 to 59", "number 41 to 59", 69, "loop range does not follow"),
        ("Loop 2 from", "Loop 3 from", 69, "loop range does not follow"),
        ("number 60 to 79", "number 60 to 59", 70, "loop range does not follow"),
        ("of loops : 4", "of loops : 5", 66, "Number of loops is 5 but 4 are listed"),
        ("of loops : 4", "of loops : four", 66, "no usable 'Number of loops'"),
    ],
)
def test_loop_block_that_does_not_fit(
    tmp_path: Path, old: str, new: str, line: int, reason: str
) -> None:
    text = CA_LOOPS.read_bytes().decode("cp1252")
    p = tmp_path / "loops.mpt"
    assert old in text
    p.write_bytes(text.replace(old, new, 1).encode("cp1252"))
    pf, r = _convert(p)
    assert pf.blocks[0].declared_rows is None
    assert (_issues(pf)[line] or "").startswith(reason)
    assert r.status is Status.NEEDS_REVIEW


def test_zero_data_rows_are_never_converted(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    pf, r = _convert(_mpt(tmp_path, rows=()))
    assert (r.status, r.points) == (Status.NEEDS_REVIEW, ())
    assert [p.describe() for p in r.problems] == ["line 10: no data rows in table 0"]

    pf = read_file(ZIR)
    assert (pf.blocks[0].header_line, pf.blocks[0].rows) == (49, ())
    assert pf.counts().is_complete()
    assert cli.main(["inspect", str(ZIR)]) == 1
    assert "table 0 has no data rows" in capsys.readouterr().out


# --------------------------------------------------------------------------- cells


def test_date_and_time_is_one_problem(tmp_path: Path) -> None:
    rows = tuple(
        ("2", "0", f"11/20/2024 11:38:4{k}.707", "0.5", "0.4987", "1.5E-003") for k in range(5)
    )
    pf, r = _convert(_mpt(tmp_path, rows=rows))
    assert pf.blocks[0].rows[0].cells[2] == "11/20/2024 11:38:40.707"
    assert r.status is Status.NEEDS_REVIEW
    (problem,) = r.problems
    assert (problem.line, problem.column) == (11, "time/s")
    assert "is a date and time" in problem.reason
    assert "5 cell(s)" in problem.reason
    assert all(p.values["time_s"] is None for p in r.points)


@pytest.mark.parametrize(
    "text",
    [
        "10-04-2017 15:06:57",
        "05/05/2022 16.10.05",
        "2024-11-20T11:38:41",
        "07/08/2022 16:41:58,7130",
    ],
)
def test_other_date_spellings_do_not_convert(tmp_path: Path, text: str) -> None:
    rows = (ROWS[0], ("2", "0", text, "0.5", "0.4987", "1.5E-003"))
    _, r = _convert(_mpt(tmp_path, rows=rows))
    assert [(p.line, "date and time" in p.reason) for p in r.problems] == [(12, True)]


def test_missing_value_text_needs_review_or_a_code(tmp_path: Path) -> None:
    pf = read_file(_mpt(tmp_path, rows=(*ROWS, ("2", "0", "0.2", "0.5", "XXX", "XXX"))))
    r = convert_parsed(pf, _own_template(pf), file_id="x")
    assert r.status is Status.NEEDS_REVIEW
    assert [(p.line, p.column) for p in r.problems] == [(13, "Ewe/V"), (13, "I/mA")]
    t = template_from_file(pf, template_id="x", version=1, missing_values=["XXX"])
    r = convert_parsed(pf, t, file_id="x")
    assert r.status is Status.CONVERTED
    assert r.missing_codes == {"XXX": {"potential_V": 1, "current_A": 1}}


def test_mixed_decimal_marks_need_review(tmp_path: Path) -> None:
    rows = (ROWS[0], ("2", "0", "0,1", "0,5", "0,4991", "1"))
    _, r = _convert(_mpt(tmp_path, rows=rows))
    assert r.status is Status.NEEDS_REVIEW


# --------------------------------------------------------------------------- no signature


@pytest.mark.parametrize("template", [CA_TEMPLATE, CV_TEMPLATE])
def test_export_without_signature_does_not_convert(template: Path) -> None:
    pf, r = _convert(NO_SIGNATURE, template)
    assert pf.reader == "generic"
    assert r.status is Status.NEEDS_REVIEW
    assert "header.missing" in {d.key for d in r.drift}


def test_export_without_signature_has_no_default_columns() -> None:
    with pytest.raises(TemplateError, match="map the columns with --map"):
        _own_template(read_file(NO_SIGNATURE))


# --------------------------------------------------------------------------- redaction


def test_redaction_masks_everything_that_identifies(tmp_path: Path) -> None:
    secrets = {
        "user": "J. Doe",
        "file": "Doe_cell7_01_CA_C01.mpr",
        "directory": "C:\\Users\\jdoe\\Desktop\\my runs\\",
        "host": "192.168.1.105",
        "device": "SP-200 (SN 0763)",
        "address": "10.54.6.74",
        "setting": "doe-settings.mps",
        "comment": "sample from Dr Doe",
        "second": "second remark",
    }
    preamble = (
        "",
        "Cyclic Voltammetry",
        "",
        "Run on channel : 1 (SN 5836)",
        f"User : {secrets['user']}",
        f"Loaded Setting File :  {secrets['setting']}",
        "Saved on :",
        f"\tFile : {secrets['file']}",
        f"\tDirectory : {secrets['directory']}",
        f"\tHost : {secrets['host']}",
        f"Device : {secrets['device']}",
        f"Address : {secrets['address']}",
        f"Comments : {secrets['comment']}",
        f"Comments : {secrets['second']}",
        "Electrode material : Au, cleaned by J. Doe",
        "Electrolyte : NaCl (0.2M)",
        "",
    )
    src = _mpt(tmp_path, preamble=preamble)
    pf = read_file(src)
    pins = ["Device", "Comments #2", "Run on channel", "Address", "Electrolyte"]
    t = template_from_file(pf, template_id="t", version=1, pins=pins)
    changed = {
        k: replace(c, value="another " + c.value) if c.from_file in pins else c
        for k, c in t.conditions.items()
    }
    template = tmp_path / "t.v1.json"
    t = replace(t, conditions=changed)
    template.write_text(json.dumps(template_to_dict(t)), encoding="utf-8")
    out = tmp_path / "out"
    args = ["convert", str(src), "--template", str(template), "--out", str(out)]
    assert cli.main([*args, "--set", "note=measured on SN 0763", "--redact"]) == 1

    record_text = (out / "small.provenance.json").read_text(encoding="utf-8")
    written = record_text + (out / "summary.csv").read_text(encoding="utf-8")
    for name, secret in secrets.items():
        assert secret not in written, name
        assert json.dumps(secret)[1:-1] not in written, name
    record = json.loads(record_text)
    for part in ("5836", "Doe", "jdoe"):
        assert part not in written, part
    masked = {k for k, v in record["metadata"].items() if v["value"] == "[redacted]"}
    assert masked == {
        "Run on channel",
        "User",
        "Loaded Setting File",
        "Saved on / File",
        "Saved on / Directory",
        "Saved on / Host",
        "Device",
        "Address",
        "Comments",
        "Comments #2",
    }
    # what does not identify anybody stays readable, with its line
    assert record["metadata"]["Electrolyte"] == {"value": "NaCl (0.2M)", "line": 18}
    assert record["metadata"]["Technique"]["value"] == "Cyclic Voltammetry"
    assert record["metadata"]["Electrode material"]["value"] == "Au, cleaned by [redacted]"


def test_redaction_of_short_values_and_serial_numbers(tmp_path: Path) -> None:
    preamble = (
        "",
        "Cyclic Voltammetry",
        "",
        "User : Bob",
        "Run on channel : 1",
        "Device : SP-200 (SN 0763)",
        "Electrolyte : Bob",
        "Electrode material : stand SN 0763",
        "Characteristic mass : 1",
        "",
    )
    src = _mpt(tmp_path, preamble=preamble)
    t = template_from_file(read_file(src), template_id="t", version=1, pins=["Electrolyte"])
    record = labcsv.convert(src, t).provenance(redact=True)
    shown = {k: v["value"] for k, v in record["metadata"].items()}
    assert shown["Electrolyte"] == "[redacted]"  # equal to the user name
    assert shown["Electrode material"] == "stand [redacted]"  # the serial number alone
    assert shown["Characteristic mass"] == "1"  # not hidden by channel 1
    assert "Bob" not in json.dumps(record)


def test_redaction_of_the_public_files() -> None:
    from labcsv.api import convert

    for path, template in ((CA, CA_TEMPLATE), (CV, CV_TEMPLATE)):
        text = json.dumps(convert(path, template).provenance(redact=True))
        for secret in ("Spectro", "192.168", "SN ", "C:", ".mpr"):
            assert secret not in text, (path.name, secret)


# --------------------------------------------------------------------------- generated files

numbers = st.decimals(min_value=D("-9.9999999"), max_value=D("9.9999999"), places=7)
names = st.sampled_from(["mode", "error", "Ns", "control/V", "cycle number", "I Range", "P/W"])


@st.composite
def generated(draw: st.DrawFn) -> tuple[str, list[tuple[Decimal, Decimal, Decimal]], bool]:
    """File text, the numbers written into it, and whether the loop block is right."""
    mark = draw(st.sampled_from([".", ","]))
    current = draw(st.sampled_from(["I/mA", "<I>/mA"]))
    extra = draw(st.lists(names, unique=True, max_size=5))
    columns = draw(st.permutations(["time/s", "Ewe/V", current, *extra]))
    values = draw(st.lists(st.tuples(numbers, numbers, numbers), min_size=1, max_size=12))

    def write(v: Decimal) -> str:
        style = draw(st.sampled_from([".7f", ".15E"]))
        return format(v, style).replace(".", mark)

    rows = []
    for t, e, i in values:
        cells = {"time/s": write(t), "Ewe/V": write(e), current: write(i)}
        rows.append("\t".join(cells.get(c, "0") for c in columns))
    preamble: list[str] = []
    right = True
    if draw(st.booleans()):
        preamble = ["", "Cyclic Voltammetry", ""]
        n_vs = draw(st.integers(0, 3))
        for k in range(n_vs):
            preamble += [f"E{k} (V)".ljust(20) + f"0{mark}{k}".ljust(20), "vs.".ljust(20) + "Ref"]
        preamble += [f"Comments : remark {k}" for k in range(draw(st.integers(0, 3)))]
        if draw(st.booleans()):
            last = len(rows) - 1 + draw(st.sampled_from([0, 0, 1]))
            right = last == len(rows) - 1
            preamble += ["", "Number of loops : 1", f"Loop 0 from point number 0 to {last}"]
        preamble.append("")
    lines = ["EC-Lab ASCII FILE", f"Nb header lines : {len(preamble) + 3}", *preamble]
    lines += ["\t".join(columns) + draw(st.sampled_from(["", "\t"])), *rows]
    ending = draw(st.sampled_from(["\n", "\r\n"]))
    return ending.join(lines) + draw(st.sampled_from(["", ending])), values, right


@settings(suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(generated())
def test_generated_files_give_back_their_numbers(
    tmp_path: Path, case: tuple[str, list[tuple[Decimal, Decimal, Decimal]], bool]
) -> None:
    text, values, right = case
    p = tmp_path / "generated.mpt"
    p.write_bytes(text.encode("cp1252"))
    pf, r = _convert(p)
    assert pf.counts().is_complete()
    assert _issues(pf) == {}
    assert r.status is (Status.CONVERTED if right else Status.NEEDS_REVIEW)
    first = text.split("\n").index(next(x for x in text.split("\n") if "Ewe/V" in x)) + 2
    assert [
        (x.source_line, x.values["time_s"], x.values["potential_V"], x.values["current_A"])
        for x in r.points
    ] == [(first + k, t, e, i / 1000) for k, (t, e, i) in enumerate(values)]


@settings(suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(st.integers(0, 33_462), st.sampled_from(["", "\t", "\r\n", "1", ".", " : "]))
def test_damaged_files_never_convert_to_other_values(tmp_path: Path, at: int, insert: str) -> None:
    """Cut the public file anywhere and add something: no exception, no lost line."""
    p = tmp_path / "damaged.mpt"
    p.write_bytes(CA_LOOPS.read_bytes()[:at] + insert.encode("ascii"))
    pf = read_file(p)
    assert pf.counts().is_complete()
    r = convert_parsed(pf, _own_template(read_file(CA_LOOPS)), file_id="x")
    if r.status is Status.CONVERTED:  # possible only once every row has been written
        assert len(r.points) == 80
        if not insert.strip():  # only cut, perhaps closed with a line ending
            _, whole = _convert(CA_LOOPS)
            assert r.points == whole.points
