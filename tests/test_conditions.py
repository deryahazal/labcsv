"""File-checked conditions: Gamry setup keys and the potential reference.

Values and line numbers are read by hand from the fixture text.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from labcsv import cli
from labcsv.batch import convert_path
from labcsv.convert import ConversionResult, Status, convert_parsed
from labcsv.readers import read_file
from labcsv.template import (
    Template,
    TemplateError,
    load_template,
    template_from_dict,
    template_to_dict,
)

ROOT = Path(__file__).resolve().parents[1]
GAMRY = ROOT / "tests" / "fixtures" / "gamry_parser"
TEMPLATES = ROOT / "templates"
TRUNCATED = "table CURVE declares 5258 rows but 10 were read (truncated file?)"


@pytest.fixture
def chrono() -> Template:
    return load_template(TEMPLATES / "gamry-dta-chronoa.v1.json")


def _variant(tmp_path: Path, old: bytes, new: bytes) -> Path:
    data = (GAMRY / "chronoa_data.dta").read_bytes()
    assert old in data
    p = tmp_path / "variant.DTA"
    p.write_bytes(data.replace(old, new))
    return p


def _run(path: Path, template: Template) -> ConversionResult:
    return convert_parsed(read_file(path), template, file_id="x")


def _reasons(r: ConversionResult) -> list[str]:
    return [p.reason for p in r.problems]


# --------------------------------------------------------------------------- recorded values


def test_pinned_values_are_checked_and_recorded(chrono: Template) -> None:
    r = _run(GAMRY / "chronoa_data.dta", chrono)
    assert _reasons(r) == [TRUNCATED]  # only the known truncation, no conflicts
    c = r.conditions
    assert (c["experiment_type"].value, c["experiment_type"].origin) == ("CHRONOA", "file")
    assert (c["experiment_type"].file_key, c["experiment_type"].line) == ("TAG", 2)
    assert (c["gamry_current_convention"].value, c["gamry_current_convention"].line) == ("1", 37)
    assert (c["gamry_ir_compensation"].value, c["gamry_ir_compensation"].line) == ("0", 27)


def test_potential_reference_comes_from_the_unit_row(chrono: Template) -> None:
    ref = _run(GAMRY / "chronoa_data.dta", chrono).conditions["potential_reference"]
    assert (ref.value, ref.origin, ref.line) == ("Ref.", "file", 66)


def test_generic_unit_row_reference(tmp_path: Path) -> None:
    p = tmp_path / "x.tsv"
    p.write_bytes(b"t\tE\tI\ns\tV vs. Ag/AgCl\tmA\n0\t0.1\t1\n")
    t = template_from_dict(
        {
            "labcsv_template": 1,
            "id": "x",
            "version": 1,
            "profile": "electrochemistry",
            "signature": {
                "delimiter": "\t",
                "decimal": ".",
                "header": ["t", "E", "I"],
                "unit_row": ["s", "V vs. Ag/AgCl", "mA"],
            },
            "fields": {
                "time_s": {"source": "t", "unit": "s"},
                "potential_V": {"source": "E", "unit": "V"},
                "current_A": {"source": "I", "unit": "mA"},
            },
            "conditions": {"potential_reference": {"value": "Ag/AgCl"}},
        }
    )
    r = _run(p, t)
    assert r.status is Status.CONVERTED
    assert r.conditions["potential_reference"].value == "Ag/AgCl"
    assert r.conditions["potential_reference"].origin == "file"


# --------------------------------------------------------------------------- conflicts


@pytest.mark.parametrize(
    ("old", "new", "name", "line"),
    [
        (b"CONVENTION\tIQUANT\t1\t", b"CONVENTION\tIQUANT\t0\t", "gamry_current_convention", 37),
        (b"IRCOMP\tSELECTOR\t0\t", b"IRCOMP\tSELECTOR\t1\t", "gamry_ir_compensation", 27),
        (b"TAG\tCHRONOA\n", b"TAG\tCV\n", "experiment_type", 2),
    ],
)
def test_changed_setup_is_a_conflict(
    tmp_path: Path, chrono: Template, old: bytes, new: bytes, name: str, line: int
) -> None:
    r = _run(_variant(tmp_path, old, new), chrono)
    assert r.status is Status.NEEDS_REVIEW
    conflict = [p for p in r.problems if p.reason.startswith("conflicting")]
    assert len(conflict) == 1
    assert f"conflicting values for {name!r}" in conflict[0].reason
    assert conflict[0].line == line
    assert [c.origin for c in r.conflicts[name]] == ["template", "file"]


def test_missing_pinned_key_is_a_warning_not_a_problem(tmp_path: Path, chrono: Template) -> None:
    p = _variant(tmp_path, b"CONVENTION\tIQUANT\t1\tCurrent Convention\n", b"")
    r = _run(p, chrono)
    assert _reasons(r) == [TRUNCATED]
    assert (
        "gamry_current_convention: CONVENTION not found in the file; "
        "template value recorded but not checked"
    ) in r.warnings
    assert r.conditions["gamry_current_convention"].origin == "template"


def test_user_value_can_conflict_with_file(chrono: Template) -> None:
    r = convert_parsed(
        read_file(GAMRY / "chronoa_data.dta"),
        chrono,
        file_id="x",
        user_values={"experiment_type": "CV"},
    )
    assert any("conflicting values for 'experiment_type'" in m for m in _reasons(r))


def test_cv_template_still_converts_cv_file() -> None:
    r = _run(GAMRY / "cv_data.dta", load_template(TEMPLATES / "gamry-dta-cv.v1.json"))
    assert r.status is Status.CONVERTED
    assert r.conditions["experiment_type"].value == "CV"


# --------------------------------------------------------------------------- schema and output


def test_from_file_round_trips(chrono: Template) -> None:
    assert chrono.conditions["gamry_current_convention"].from_file == "CONVENTION"
    raw = json.loads((TEMPLATES / "gamry-dta-chronoa.v1.json").read_text(encoding="utf-8"))
    assert template_to_dict(chrono) == raw


def test_empty_from_file_is_rejected() -> None:
    raw = json.loads((TEMPLATES / "gamry-dta-cv.v1.json").read_text(encoding="utf-8"))
    raw["conditions"]["experiment_type"]["from_file"] = " "
    with pytest.raises(TemplateError, match="from_file"):
        template_from_dict(raw)


def test_provenance_records_file_key_and_line(tmp_path: Path, chrono: Template) -> None:
    src = tmp_path / "in"
    src.mkdir()
    _variant(src, b"CONVENTION\tIQUANT\t1\t", b"CONVENTION\tIQUANT\t0\t")
    convert_path(src, chrono, tmp_path / "out")
    rec = json.loads((tmp_path / "out" / "variant.provenance.json").read_text(encoding="utf-8"))
    assert rec["conditions"]["gamry_current_convention"] == {
        "value": "0",
        "origin": "file",
        "file_key": "CONVENTION",
        "line": 37,
    }
    assert rec["conflicts"]["gamry_current_convention"] == [
        {"value": "1", "origin": "template"},
        {"value": "0", "origin": "file", "file_key": "CONVENTION", "line": 37},
    ]


# --------------------------------------------------------------------------- make-template


def test_make_template_pins_gamry_setup(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "chrono.v1.json"
    cli.main(
        [
            "make-template",
            str(GAMRY / "chronoa_data.dta"),
            "--tables",
            "CURVE",
            "--pin",
            "PSTATMODEL",
            "--out",
            str(out),
        ]
    )
    printed = capsys.readouterr().out
    assert "pinned gamry_current_convention = '1' (file key CONVENTION)" in printed
    conditions = json.loads(out.read_text(encoding="utf-8"))["conditions"]
    assert conditions == {
        "experiment_type": {"value": "CHRONOA", "origin": "template", "from_file": "TAG"},
        "gamry_current_convention": {"value": "1", "origin": "template", "from_file": "CONVENTION"},
        "gamry_ir_compensation": {"value": "0", "origin": "template", "from_file": "IRCOMP"},
        "PSTATMODEL": {"value": "4", "origin": "template", "from_file": "PSTATMODEL"},
    }


def test_make_template_unknown_pin(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = cli.main(
        [
            "make-template",
            str(GAMRY / "chronoa_data.dta"),
            "--pin",
            "NOPE",
            "--out",
            str(tmp_path / "x.v1.json"),
        ]
    )
    assert code == cli.EXIT_ERROR
    assert "--pin NOPE: no such metadata key" in capsys.readouterr().err
