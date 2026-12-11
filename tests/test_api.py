"""The Python interface (labcsv.convert and labcsv.Result).

The API must reach the same decisions and the same output as the command
line; most tests compare the two directly.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

import labcsv
from labcsv import cli

ROOT = Path(__file__).resolve().parents[1]
DEMO_A = ROOT / "examples" / "demo_a"
TEMPLATES = ROOT / "templates"
GAMRY = ROOT / "tests" / "fixtures" / "gamry_parser"

RUN1 = DEMO_A / "run1_semicolon.csv"
RUN1_TPL = TEMPLATES / "ec-semicolon-ms-mV-mA.v1.json"


def _cli_convert(source: Path, template: Path, out: Path, *extra: str) -> None:
    cli.main(["convert", str(source), "--template", str(template), "--out", str(out), *extra])


def test_public_names() -> None:
    for name in labcsv.__all__:
        assert hasattr(labcsv, name), name


def test_converted_file() -> None:
    r = labcsv.convert(RUN1, RUN1_TPL)
    assert r.status is labcsv.Status.CONVERTED
    assert r.ok
    assert r.points == 3
    assert r.problems == ()
    assert r.file_id == r.sha256[:12]
    assert r.columns[:8] == [
        "measurement_id",
        "file_id",
        "source_line",
        "block_id",
        "seq",
        "time_s",
        "potential_V",
        "current_A",
    ]
    assert repr(r) == "<labcsv.Result converted 'run1_semicolon.csv', 3 points>"
    assert "converted, 3 points, decimal ',' from template" in r.report()


def test_rows_are_exact_and_in_source_order() -> None:
    rows = labcsv.convert(str(RUN1), str(RUN1_TPL)).rows()
    assert [r["source_line"] for r in rows] == [2, 3, 4]
    assert [r["seq"] for r in rows] == [0, 1, 2]
    # mV and mA in the source, exact decimals in SI
    assert rows[0]["potential_V"] == Decimal("0.1")
    assert rows[0]["current_A"] == Decimal("-0.0008")
    assert all(isinstance(r["time_s"], Decimal) for r in rows)


def test_write_csv_matches_cli_output(tmp_path: Path) -> None:
    _cli_convert(RUN1, RUN1_TPL, tmp_path / "cli")
    written = labcsv.convert(RUN1, RUN1_TPL).write_csv(tmp_path / "api.csv")
    assert written.read_bytes() == (tmp_path / "cli" / "run1_semicolon.csv").read_bytes()


def test_write_csv_never_overwrites(tmp_path: Path) -> None:
    target = tmp_path / "out.csv"
    target.write_text("keep", encoding="utf-8")
    with pytest.raises(FileExistsError):
        labcsv.convert(RUN1, RUN1_TPL).write_csv(target)
    assert target.read_text(encoding="utf-8") == "keep"


def test_provenance_matches_cli_record(tmp_path: Path) -> None:
    _cli_convert(RUN1, RUN1_TPL, tmp_path / "out", "--set", "sample=S1")
    on_disk = json.loads((tmp_path / "out" / "run1_semicolon.provenance.json").read_text("utf-8"))
    record = labcsv.convert(RUN1, RUN1_TPL, values={"sample": "S1"}).provenance()
    assert record["output"] is None
    assert record["conditions"]["sample"] == {"value": "S1", "origin": "user"}
    for key in ("output", "created_utc"):
        on_disk.pop(key)
        record.pop(key)
    assert record == on_disk


def test_gamry_multiple_tables_keep_order() -> None:
    r = labcsv.convert(GAMRY / "cv_data.dta", TEMPLATES / "gamry-dta-cv.v1.json")
    assert r.ok, r.report()
    rows = r.rows()
    lines = [row["source_line"] for row in rows]
    assert lines == sorted(lines)
    assert len({row["block_id"] for row in rows}) > 1
    assert any(c.startswith("aux__") for c in r.columns)


def test_needs_review_data_only_on_request(tmp_path: Path) -> None:
    r = labcsv.convert(GAMRY / "chronoa_data.dta", TEMPLATES / "gamry-dta-chronoa.v1.json")
    assert r.status is labcsv.Status.NEEDS_REVIEW
    assert not r.ok
    assert r.problems[0].line == 65
    with pytest.raises(labcsv.NotConvertedError) as info:
        r.rows()
    message = str(info.value)
    assert "needs_review" in message and "line 65" in message and "allow_review" in message
    assert info.value.result is r
    assert len(r.rows(allow_review=True)) == r.points == 10
    # writing a standard CSV is never allowed for a file that needs review
    with pytest.raises(labcsv.NotConvertedError):
        r.write_csv(tmp_path / "x.csv")
    assert not (tmp_path / "x.csv").exists()


def test_unsupported_file_has_no_data(tmp_path: Path) -> None:
    source = tmp_path / "notes.txt"
    source.write_text("just a note\nno table here\n", encoding="utf-8")
    r = labcsv.convert(source, RUN1_TPL)
    assert r.status is labcsv.Status.UNSUPPORTED
    with pytest.raises(labcsv.NotConvertedError) as info:
        r.rows(allow_review=True)
    assert "allow_review" not in str(info.value)


def test_template_object_and_options() -> None:
    tpl = labcsv.load_template(TEMPLATES / "ec-comma-s-V-A.v1.json")
    assert isinstance(tpl, labcsv.Template)
    r = labcsv.convert(DEMO_A / "run2_comma.csv", tpl, decimal=".")
    assert r.ok
    assert r.conversion.decimal_origin == "user"


def test_drift_is_review_not_exception() -> None:
    r = labcsv.convert(DEMO_A / "run2_comma.csv", RUN1_TPL)
    assert r.status is labcsv.Status.NEEDS_REVIEW
    assert r.problems[0].reason.startswith("template does not fit")


def test_bad_arguments_raise(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="decimal"):
        labcsv.convert(RUN1, RUN1_TPL, decimal=";")  # type: ignore[arg-type]
    with pytest.raises(IsADirectoryError):
        labcsv.convert(DEMO_A, RUN1_TPL)
    with pytest.raises(FileNotFoundError):
        labcsv.convert(tmp_path / "missing.csv", RUN1_TPL)
    bad = tmp_path / "x.v1.json"
    bad.write_text("{", encoding="utf-8")
    with pytest.raises(labcsv.TemplateError):
        labcsv.convert(RUN1, bad)


def test_to_pandas(tmp_path: Path) -> None:
    pd = pytest.importorskip("pandas")
    source = tmp_path / "gap.csv"
    source.write_bytes((DEMO_A / "run2_comma.csv").read_bytes().replace(b"-0.000400", b""))
    r = labcsv.convert(source, TEMPLATES / "ec-comma-s-V-A.v1.json")
    assert r.ok, r.report()
    df = r.to_pandas()
    assert list(df.columns) == r.columns
    assert str(df["current_A"].dtype) == "float64"
    assert str(df["source_line"].dtype) == "int64"
    assert pd.isna(df["current_A"][1])
    assert df["potential_V"].tolist() == [0.1, 0.2, 0.1]
    assert df.attrs["labcsv"]["status"] == "converted"
    assert df.attrs["labcsv"]["sha256"] == r.sha256


def test_to_pandas_refuses_review() -> None:
    pytest.importorskip("pandas")
    r = labcsv.convert(GAMRY / "chronoa_data.dta", TEMPLATES / "gamry-dta-chronoa.v1.json")
    with pytest.raises(labcsv.NotConvertedError):
        r.to_pandas()
    assert len(r.to_pandas(allow_review=True)) == 10
