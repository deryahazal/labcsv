"""``labcsv inspect`` output and exit codes."""

from __future__ import annotations

from pathlib import Path

import pytest

from labcsv import cli

DEMO_A = Path(__file__).resolve().parents[1] / "examples" / "demo_a"


def test_inspect_clean_file(capsys: pytest.CaptureFixture[str]) -> None:
    code = cli.main(["inspect", str(DEMO_A / "run1_semicolon.csv")])
    out = capsys.readouterr().out
    assert code == cli.EXIT_OK
    assert "delimiter:   semicolon (';')" in out
    assert "decimal:     ','" in out
    assert "header:      line 1  ['t/ms', 'E/mV', 'I/mA']" in out
    assert "lines:       total 4 = header 1 + meta 0 + blank 0 + data 3 + issue 0" in out
    assert "  3 | 500;200;-0,400" in out
    assert out.rstrip().endswith("status:      ok")


def test_inspect_reports_issues_and_needs_review(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    p = tmp_path / "bad.csv"
    p.write_bytes(b"t;E;I\n0;1;2\n3;4\n")
    code = cli.main(["inspect", str(p)])
    out = capsys.readouterr().out
    assert code == cli.EXIT_REVIEW
    assert "line 3: expected 3 fields, found 2 | 3;4" in out
    assert "status:      needs review" in out


def test_inspect_ambiguous_decimal(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    p = tmp_path / "amb.csv"
    p.write_bytes(b"n;m\n1,234;5\n2,500;6\n")
    assert cli.main(["inspect", str(p)]) == cli.EXIT_REVIEW
    out = capsys.readouterr().out
    assert "decimal:     not decided" in out
    assert "thousands separator" in out


def test_inspect_gamry_truncated_file(capsys: pytest.CaptureFixture[str]) -> None:
    fixture = Path(__file__).parent / "fixtures" / "gamry_parser" / "chronoa_data.dta"
    assert cli.main(["inspect", str(fixture)]) == cli.EXIT_REVIEW
    out = capsys.readouterr().out
    assert "reader:      gamry_dta" in out
    assert "table:       CURVE" in out
    assert "declared:    5258 rows" in out
    assert "table CURVE declares 5258 rows but 10 were read" in out


def test_inspect_missing_file(tmp_path: Path) -> None:
    assert cli.main(["inspect", str(tmp_path / "nope.csv")]) == cli.EXIT_ERROR
