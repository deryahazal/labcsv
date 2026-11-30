"""Provenance records (#13), batch conversion (#14) and the CLI (#15)."""

from __future__ import annotations

import csv
import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from labcsv import batch, cli
from labcsv.batch import OutputNotEmpty, convert_path, plan_outputs
from labcsv.convert import Status
from labcsv.provenance import REDACTED, sha256_file
from labcsv.template import Template, load_template

ROOT = Path(__file__).resolve().parents[1]
DEMO_A = ROOT / "examples" / "demo_a"
GAMRY = ROOT / "tests" / "fixtures" / "gamry_parser"
TEMPLATES = ROOT / "templates"
FIXED_CLOCK = "2027-01-01T00:00:00Z"


@pytest.fixture
def ec_template() -> Template:
    return load_template(TEMPLATES / "ec-semicolon-ms-mV-mA.v1.json")


@pytest.fixture
def mixed_folder(tmp_path: Path) -> Path:
    """Two good files with the same name, one changed export, one non-table."""
    src = tmp_path / "in"
    (src / "a").mkdir(parents=True)
    (src / "b").mkdir()
    shutil.copy(DEMO_A / "run1_semicolon.csv", src / "a" / "run.csv")
    (src / "b" / "run.csv").write_bytes(b"t/ms;E/mV;I/mA\n0;100;-0,800\n500;200;-0,400\n")
    (src / "a" / "changed.csv").write_bytes(b"t/ms;E/mV;I/A\n0;100;-0,0008\n")
    (src / "note.txt").write_bytes(b"not a table\n")
    (src / ".hidden.csv").write_bytes(b"t/ms;E/mV;I/mA\n0;1;2\n")
    return src


def _json(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


# --------------------------------------------------------------------------- batch


def test_mixed_folder(tmp_path: Path, mixed_folder: Path, ec_template: Template) -> None:
    out = tmp_path / "out"
    report = convert_path(mixed_folder, ec_template, out, clock=lambda: FIXED_CLOCK)
    status = {o.source.as_posix(): o.status for o in report.outcomes}
    assert status == {
        "a/changed.csv": Status.NEEDS_REVIEW,
        "a/run.csv": Status.CONVERTED,
        "b/run.csv": Status.CONVERTED,
        "note.txt": Status.UNSUPPORTED,
    }
    files = sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file())
    assert files == [
        "a/changed.provenance.json",
        "a/run.csv",
        "a/run.provenance.json",
        "b/run.csv",
        "b/run.provenance.json",
        "note.provenance.json",
        "summary.csv",
    ]
    assert not (out / batch.STAGING).exists()

    with (out / "summary.csv").open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert [r["status"] for r in rows] == ["needs_review", "converted", "converted", "unsupported"]
    assert (
        rows[0]["first_problem"] == "template does not fit: columns missing from the file: ['I/mA']"
    )
    assert rows[1]["output"] == "a/run.csv"


def test_provenance_record_matches_files(
    tmp_path: Path, mixed_folder: Path, ec_template: Template
) -> None:
    out = tmp_path / "out"
    convert_path(mixed_folder, ec_template, out, clock=lambda: FIXED_CLOCK)
    rec = _json(out / "a" / "run.provenance.json")
    assert rec["status"] == "converted"
    assert rec["source"]["path_relative"] == "a/run.csv"
    assert rec["source"]["sha256"] == sha256_file(mixed_folder / "a" / "run.csv")
    assert rec["output"]["sha256"] == sha256_file(out / "a" / "run.csv")
    assert rec["decimal_used"] == {"mark": ",", "origin": "template"}
    assert rec["fields"]["current_A"] == {
        "source_column": "I/mA",
        "quantity": "current",
        "from_unit": "mA",
        "factor": "0.001",
    }
    assert rec["lines"] == {"total": 4, "header": 1, "meta": 0, "blank": 0, "data": 3, "issue": 0}
    assert rec["created_utc"] == FIXED_CLOCK

    review = _json(out / "a" / "changed.provenance.json")
    assert review["output"] is None
    assert [d["key"] for d in review["drift"]] == ["header.missing", "header.unexpected"]


def test_same_input_gives_identical_outputs(
    tmp_path: Path, mixed_folder: Path, ec_template: Template
) -> None:
    convert_path(mixed_folder, ec_template, tmp_path / "o1", clock=lambda: FIXED_CLOCK)
    convert_path(mixed_folder, ec_template, tmp_path / "o2", clock=lambda: FIXED_CLOCK)
    for p in (tmp_path / "o1").rglob("*"):
        if p.is_file():
            twin = tmp_path / "o2" / p.relative_to(tmp_path / "o1")
            assert p.read_bytes() == twin.read_bytes(), p.name


def test_only_created_utc_changes_between_runs(
    tmp_path: Path, mixed_folder: Path, ec_template: Template
) -> None:
    convert_path(mixed_folder, ec_template, tmp_path / "o1", clock=lambda: FIXED_CLOCK)
    convert_path(mixed_folder, ec_template, tmp_path / "o2", clock=lambda: "2030-05-05T00:00:00Z")
    a = _json(tmp_path / "o1" / "a" / "run.provenance.json")
    b = _json(tmp_path / "o2" / "a" / "run.provenance.json")
    assert a.pop("created_utc") != b.pop("created_utc")
    assert a == b


def test_output_folder_must_be_new_or_empty(
    tmp_path: Path, mixed_folder: Path, ec_template: Template
) -> None:
    out = tmp_path / "out"
    out.mkdir()
    (out / "old.csv").write_text("keep me", encoding="utf-8")
    with pytest.raises(OutputNotEmpty):
        convert_path(mixed_folder, ec_template, out)
    assert (out / "old.csv").read_text(encoding="utf-8") == "keep me"


def test_sources_are_not_modified(
    tmp_path: Path, mixed_folder: Path, ec_template: Template
) -> None:
    before = {p: p.read_bytes() for p in mixed_folder.rglob("*") if p.is_file()}
    convert_path(mixed_folder, ec_template, tmp_path / "out")
    after = {p: p.read_bytes() for p in mixed_folder.rglob("*") if p.is_file()}
    assert before == after


def test_output_inside_input_folder_is_skipped(tmp_path: Path, ec_template: Template) -> None:
    src = tmp_path / "in"
    src.mkdir()
    shutil.copy(DEMO_A / "run1_semicolon.csv", src / "run1.csv")
    report = convert_path(src, ec_template, src / "review")
    assert [o.source.as_posix() for o in report.outcomes] == ["run1.csv"]


def test_one_crashing_file_does_not_stop_the_batch(
    tmp_path: Path, mixed_folder: Path, ec_template: Template, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = batch.read_file

    def flaky(path: Path) -> Any:
        if path.parent.name == "b":
            raise RuntimeError("simulated reader bug")
        return real(path)

    monkeypatch.setattr(batch, "read_file", flaky)
    out = tmp_path / "out"
    report = convert_path(mixed_folder, ec_template, out)
    status = {o.source.as_posix(): o.status for o in report.outcomes}
    assert status["b/run.csv"] is Status.ERROR
    assert status["a/run.csv"] is Status.CONVERTED
    rec = _json(out / "b" / "run.provenance.json")
    assert rec["status"] == "error"
    assert "simulated reader bug" in rec["problems"][0]["reason"]
    assert not (out / "b" / "run.csv").exists()


def test_plan_outputs_avoids_collisions() -> None:
    plan = plan_outputs(
        [Path("run.csv"), Path("run.DTA"), Path("x/run.csv"), Path("summary.csv"), Path("a.txt")]
    )
    assert plan == {
        Path("run.csv"): Path("run.csv"),
        Path("run.DTA"): Path("run.DTA"),
        Path("x/run.csv"): Path("x/run"),
        Path("summary.csv"): Path("summary.csv"),
        Path("a.txt"): Path("a"),
    }


def test_gamry_redaction(tmp_path: Path) -> None:
    src = tmp_path / "in"
    src.mkdir()
    text = (
        (GAMRY / "chronoa_data.dta")
        .read_bytes()
        .replace(
            b"TAG\tCHRONOA\n",
            b"TAG\tCHRONOA\nOPERATOR\tLABEL\tJane Doe\tOperator\n"
            b"DATAFILE\tLABEL\tC:\\Users\\jane\\run.DTA\tFile\n",
        )
    )
    (src / "cv.DTA").write_bytes(text)
    template = load_template(TEMPLATES / "gamry-dta-chronoa.v1.json")

    convert_path(src, template, tmp_path / "plain")
    plain = _json(tmp_path / "plain" / "cv.provenance.json")["metadata"]
    assert plain["OPERATOR"]["value"] == "Jane Doe"

    convert_path(src, template, tmp_path / "red", redact=True)
    rec = _json(tmp_path / "red" / "cv.provenance.json")
    meta = rec["metadata"]
    assert rec["redacted"] is True
    for key in ("OPERATOR", "DATAFILE", "PSTAT", "PSTATSERIALNO", "PSTATSECTION"):
        assert meta[key]["value"] == REDACTED, key
    assert meta["TAG"]["value"] == "CHRONOA"
    assert meta["OPERATOR"]["line"] == 3
    assert "Jane" not in (tmp_path / "red" / "cv.provenance.json").read_text(encoding="utf-8")


def test_gamry_cv_batch(tmp_path: Path) -> None:
    report = convert_path(
        GAMRY / "cv_data.dta", load_template(TEMPLATES / "gamry-dta-cv.v1.json"), tmp_path / "o"
    )
    (outcome,) = report.outcomes
    assert (outcome.status, outcome.points) == (Status.CONVERTED, 50)
    rec = _json(tmp_path / "o" / "cv_data.provenance.json")
    assert [t["id"] for t in rec["tables"]] == ["CURVE1", "CURVE2", "CURVE3", "CURVE4", "CURVE5"]
    assert rec["aux_columns"] == ["Pt", "Vu", "Sig", "Ach", "IERange", "Over"]


# --------------------------------------------------------------------------- CLI


def test_cli_convert_exit_codes(
    tmp_path: Path, mixed_folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tpl = str(TEMPLATES / "ec-semicolon-ms-mV-mA.v1.json")
    assert (
        cli.main(
            [
                "convert",
                str(DEMO_A / "run1_semicolon.csv"),
                "--template",
                tpl,
                "--out",
                str(tmp_path / "ok"),
            ]
        )
        == cli.EXIT_OK
    )
    assert (
        cli.main(
            ["convert", str(mixed_folder), "--template", tpl, "--out", str(tmp_path / "mixed")]
        )
        == cli.EXIT_REVIEW
    )
    out = capsys.readouterr().out
    assert "4 file(s): 2 converted, 1 needs_review, 1 unsupported" in out
    # existing output folder, missing input, bad --set
    assert (
        cli.main(
            ["convert", str(mixed_folder), "--template", tpl, "--out", str(tmp_path / "mixed")]
        )
        == cli.EXIT_ERROR
    )
    assert (
        cli.main(
            ["convert", str(tmp_path / "nope"), "--template", tpl, "--out", str(tmp_path / "x")]
        )
        == cli.EXIT_ERROR
    )
    assert (
        cli.main(
            [
                "convert",
                str(mixed_folder),
                "--template",
                tpl,
                "--set",
                "novalue",
                "--out",
                str(tmp_path / "y"),
            ]
        )
        == cli.EXIT_ERROR
    )


def test_cli_convert_rejects_invalid_template(tmp_path: Path) -> None:
    bad = tmp_path / "bad.v1.json"
    bad.write_text('{"labcsv_template": 1}', encoding="utf-8")
    code = cli.main(["convert", str(DEMO_A), "--template", str(bad), "--out", str(tmp_path / "o")])
    assert code == cli.EXIT_ERROR
    assert not (tmp_path / "o").exists()


def test_cli_make_template_then_convert(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    tpl = tmp_path / "tpl" / "tab-uA.v1.json"
    code = cli.main(
        [
            "make-template",
            str(DEMO_A / "run3_tab.tsv"),
            "--map",
            "time_s=t",
            "--map",
            "potential_V=E",
            "--map",
            "current_A=I",
            "--out",
            str(tpl),
        ]
    )
    assert code == cli.EXIT_OK
    assert "check on run3_tab.tsv: converted" in capsys.readouterr().out
    saved = _json(tpl)
    assert saved["signature"]["unit_row"] == ["s", "V", chr(0xB5) + "A"]
    assert saved["fields"]["current_A"]["unit"] == chr(0xB5) + "A"
    # never overwrite
    again = [
        "make-template",
        str(DEMO_A / "run3_tab.tsv"),
        "--map",
        "potential_V=E",
        "--map",
        "current_A=I",
        "--out",
        str(tpl),
    ]
    assert cli.main(again) == cli.EXIT_ERROR
    # the new template converts the file
    assert (
        cli.main(
            [
                "convert",
                str(DEMO_A / "run3_tab.tsv"),
                "--template",
                str(tpl),
                "--out",
                str(tmp_path / "o"),
            ]
        )
        == cli.EXIT_OK
    )


def test_cli_make_template_gamry_defaults(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tpl = tmp_path / "chrono.v1.json"
    code = cli.main(
        ["make-template", str(GAMRY / "chronoa_data.dta"), "--tables", "CURVE", "--out", str(tpl)]
    )
    out = capsys.readouterr().out
    assert code == cli.EXIT_REVIEW  # saved, but the sample file itself is truncated
    assert "declares 5258 rows but 10 were read" in out
    assert _json(tpl)["fields"]["current_A"] == {"source": "Im", "unit": "A"}


def test_cli_make_template_unknown_unit(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    src = tmp_path / "x.csv"
    src.write_bytes(b"time;volt;amp\n0;1;2\n")
    args = [
        "make-template",
        str(src),
        "--map",
        "potential_V=volt",
        "--map",
        "current_A=amp",
        "--out",
        str(tmp_path / "x.v1.json"),
    ]
    assert cli.main(args) == cli.EXIT_ERROR
    assert "--unit potential_V=UNIT" in capsys.readouterr().err
    args += ["--unit", "potential_V=V", "--unit", "current_A=mA"]
    assert cli.main(args) == cli.EXIT_OK


def test_cli_make_template_needs_versioned_name(tmp_path: Path) -> None:
    code = cli.main(
        [
            "make-template",
            str(DEMO_A / "run2_comma.csv"),
            "--map",
            "potential_V=E/V",
            "--map",
            "current_A=I/A",
            "--out",
            str(tmp_path / "plain.json"),
        ]
    )
    assert code == cli.EXIT_ERROR


# --------------------------------------------------------------------------- check


def test_cli_check_reports_without_writing(
    tmp_path: Path, mixed_folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    before = sorted(p.relative_to(tmp_path) for p in tmp_path.rglob("*"))
    tpl = str(TEMPLATES / "ec-semicolon-ms-mV-mA.v1.json")
    assert cli.main(["check", str(mixed_folder), "--template", tpl]) == cli.EXIT_REVIEW
    out = capsys.readouterr().out
    assert "needs_review  a/changed.csv\n" in out
    assert "  - template does not fit: columns missing from the file: ['I/mA']\n" in out
    assert "converted     a/run.csv  (3 points, decimal ',' from template)\n" in out
    assert "unsupported   note.txt\n  - no data table found\n" in out
    assert "warning: no data table found" not in out  # not repeated
    assert "4 file(s): 2 converted, 1 needs_review, 1 unsupported" in out
    assert out.rstrip().endswith("nothing was written")
    assert sorted(p.relative_to(tmp_path) for p in tmp_path.rglob("*")) == before


def test_cli_check_clean_file(capsys: pytest.CaptureFixture[str]) -> None:
    tpl = str(TEMPLATES / "gamry-dta-cv.v1.json")
    assert cli.main(["check", str(GAMRY / "cv_data.dta"), "--template", tpl]) == cli.EXIT_OK
    assert (
        "converted     cv_data.dta  (50 points, decimal '.' from file)" in capsys.readouterr().out
    )


def test_cli_check_lists_problems_with_lines(capsys: pytest.CaptureFixture[str]) -> None:
    tpl = str(TEMPLATES / "gamry-dta-chronoa.v1.json")
    assert cli.main(["check", str(GAMRY / "chronoa_data.dta"), "--template", tpl]) == (
        cli.EXIT_REVIEW
    )
    out = capsys.readouterr().out
    assert "  - line 65: table CURVE declares 5258 rows but 10 were read" in out


def test_cli_check_passes_user_values(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    tpl = str(TEMPLATES / "gamry-dta-chronoa.v1.json")
    args = ["check", str(GAMRY / "chronoa_data.dta"), "--template", tpl]
    cli.main([*args, "--set", "experiment_type=CV"])
    assert "conflicting values for 'experiment_type'" in capsys.readouterr().out


def test_cli_check_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tpl = str(TEMPLATES / "ec-semicolon-ms-mV-mA.v1.json")
    assert cli.main(["check", str(tmp_path / "nope"), "--template", tpl]) == cli.EXIT_ERROR
    assert cli.main(["check", str(DEMO_A), "--template", str(tmp_path / "x.v1.json")]) == (
        cli.EXIT_ERROR
    )

    def boom(path: Path) -> Any:
        raise RuntimeError("simulated reader bug")

    monkeypatch.setattr(cli, "read_file", boom)
    assert cli.main(["check", str(DEMO_A / "run1_semicolon.csv"), "--template", tpl]) == (
        cli.EXIT_ERROR
    )
