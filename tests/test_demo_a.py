"""Demo A against the hand-made answer key (issue #4).

Skipped until tests/reference/demo_a.csv and demo_a_checks.json exist. Both
are written by hand, independently of LabCSV (see tests/reference/README.md).
"""

from __future__ import annotations

import csv
import json
from decimal import Decimal
from itertools import pairwise
from pathlib import Path

import pytest

from labcsv.convert import Point, Status, convert_parsed
from labcsv.readers.generic import GenericReader
from labcsv.template import load_template

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / "tests" / "reference"
KEY = REFERENCE / "demo_a.csv"
CHECKS = REFERENCE / "demo_a_checks.json"

pytestmark = pytest.mark.skipif(
    not KEY.exists() or not CHECKS.exists(),
    reason="answer key not written yet (tests/reference/README.md)",
)

RUNS = [
    ("run1_semicolon.csv", "ec-semicolon-ms-mV-mA.v1.json"),
    ("run2_comma.csv", "ec-comma-s-V-A.v1.json"),
    ("run3_tab.tsv", "ec-tab-unitrow-s-V-uA.v1.json"),
]
COLUMNS = ("time_s", "potential_V", "current_A")


def _answer_key() -> list[dict[str, Decimal]]:
    with KEY.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert [int(r["seq"]) for r in rows] == list(range(len(rows))), "seq must be 0, 1, 2, ..."
    return [{c: Decimal(r[c]) for c in COLUMNS} for r in rows]


def _trapezoid_charge(points: list[Point]) -> Decimal:
    total = Decimal(0)
    for a, b in pairwise(points):
        t0, t1 = a.values["time_s"], b.values["time_s"]
        i0, i1 = a.values["current_A"], b.values["current_A"]
        assert None not in (t0, t1, i0, i1)
        total += (t1 - t0) * (i0 + i1) / 2  # type: ignore[operator]
    return total


@pytest.mark.parametrize(("name", "template"), RUNS)
def test_run_matches_answer_key(name: str, template: str) -> None:
    pf = GenericReader().read(ROOT / "examples" / "demo_a" / name)
    result = convert_parsed(pf, load_template(ROOT / "templates" / template), file_id=name)
    assert result.status is Status.CONVERTED, [p.describe() for p in result.problems]

    key = _answer_key()
    assert len(result.points) == len(key)
    for point, expected in zip(result.points, key, strict=True):
        for column in COLUMNS:
            assert point.values[column] == expected[column], (name, point.seq, column)

    checks = json.loads(CHECKS.read_text(encoding="utf-8"))
    assert len(result.points) == checks["points"]
    assert _trapezoid_charge(list(result.points)) == Decimal(checks["charge_C"])
