"""Skeleton tests: packaging, CLI wiring, small helpers that already exist."""

from __future__ import annotations

from pathlib import Path

import pytest

import labcsv
from labcsv import cli
from labcsv.convert import EC_COLUMNS, Status
from labcsv.lines import LineCounts
from labcsv.provenance import file_id, sha256_file

ROOT = Path(__file__).resolve().parents[1]


def test_version() -> None:
    assert labcsv.__version__


def test_citation_version_matches_the_package() -> None:
    """pyproject.toml reads the version from __init__.py; CITATION.cff must agree."""
    lines = (ROOT / "CITATION.cff").read_text(encoding="utf-8").splitlines()
    (line,) = [ln for ln in lines if ln.startswith("version:")]
    assert line.split(":", 1)[1].strip().strip('"') == labcsv.__version__
    assert 'dynamic = ["version"]' in (ROOT / "pyproject.toml").read_text(encoding="utf-8")


def test_cli_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["--version"])
    assert exc.value.code == 0
    assert labcsv.__version__ in capsys.readouterr().out


def test_cli_requires_command() -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main([])
    assert exc.value.code != 0


def test_convert_missing_input_returns_error_code() -> None:
    assert cli.main(["convert", "x", "--template", "t.json", "--out", "o"]) == cli.EXIT_ERROR


def test_status_values() -> None:
    assert {s.value for s in Status} == {"converted", "needs_review", "unsupported", "error"}


def test_ec_columns_start_with_provenance() -> None:
    assert EC_COLUMNS[:5] == ("measurement_id", "file_id", "source_line", "block_id", "seq")


def test_line_counts_complete() -> None:
    assert LineCounts(total=5, header=1, meta=0, blank=1, data=3, issue=0).is_complete()
    assert not LineCounts(total=5, header=1, meta=0, blank=0, data=3, issue=0).is_complete()
    gap = LineCounts(total=5, header=1, meta=0, blank=1, data=3, issue=0, numbered=False)
    assert not gap.is_complete()


def test_sha256_and_file_id(tmp_path: Path) -> None:
    p = tmp_path / "a.txt"
    p.write_bytes(b"abc")
    digest = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    assert sha256_file(p) == digest
    assert file_id(p) == digest[:12]
