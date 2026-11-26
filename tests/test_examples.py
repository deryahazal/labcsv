"""Checks on the example inputs themselves (bytes, encoding, layout)."""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEMO_A = ROOT / "examples" / "demo_a"


def test_demo_a_inputs_exist_with_lf_endings() -> None:
    for name in ("run1_semicolon.csv", "run2_comma.csv", "run3_tab.tsv"):
        data = (DEMO_A / name).read_bytes()
        assert b"\r\n" not in data, name
        assert data.endswith(b"\n"), name


def test_demo_a_run3_unit_row_is_utf8_micro() -> None:
    lines = (DEMO_A / "run3_tab.tsv").read_text(encoding="utf-8").splitlines()
    assert lines[1].split("\t") == ["s", "V", "\u00b5A"]


def test_templates_are_valid_json_with_format_version() -> None:
    for path in (ROOT / "templates").glob("*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["labcsv_template"] == 1, path.name
        assert path.name == f"{data['id']}.v{data['version']}.json"
