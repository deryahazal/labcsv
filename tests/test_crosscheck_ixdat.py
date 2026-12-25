"""Cross-check of the EC-Lab .mpt reader against an independent reader.

ixdat (https://github.com/ixdat/ixdat, MIT) is a separate implementation.
Running LabCSV twice would not be independent evidence; agreement with another
reader is. The comparison covers every row and every column: row count, source
order, time/s, Ewe/V, the current and all auxiliary columns, on the public
test files and on generated files with either decimal mark.

The tests are skipped unless the optional extra is installed:

    python -m pip install -e ".[dev,crosscheck]"

Known differences, kept on purpose:

- ixdat does not look at the column ``error``; LabCSV sends a file with a flagged
  point to review.
- ixdat reads a value it cannot parse, such as ``XXX``, as 0 with a warning;
  LabCSV sends the file to review.
- ixdat does not compare the loop block with the number of rows; LabCSV reports
  a file with fewer rows as truncated.
- ixdat does not read files without preamble (``Nb header lines : 3``), so these
  are not cross-checked here.
"""

from __future__ import annotations

import tempfile
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from labcsv.convert import ConversionResult, Status, convert_parsed
from labcsv.numbers import parse_number
from labcsv.readers import read_file
from labcsv.template import Template, load_template, template_from_file

# Imported first, so that its font cache stays in the usual place.
pytest.importorskip("matplotlib.font_manager")
# ixdat creates a folder in the home directory on import; a test must not.
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as _home:
    with mock.patch.object(Path, "home", return_value=Path(_home)):
        ixdat = pytest.importorskip("ixdat")

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures" / "biologic"
TEMPLATES = ROOT / "templates"
CA = FIX / "multiple_techniques_dataset_01_05_CA_C01.mpt"
CA_LOOPS = FIX / "v1150_CA.mpt"
CV = FIX / "2022-09-19 11_27_59 test-21_01_01_CV_C01.mpt"


def _assert_same(path: Path, template: Template | None = None) -> tuple[ConversionResult, Any]:
    """Every row and every column of both readers agree."""
    pf = read_file(path)
    template = template or template_from_file(pf, template_id="x", version=1)
    ours = convert_parsed(pf, template, file_id="x")
    theirs = ixdat.Measurement.read(path, reader="biologic")

    # SI values against the file's own units: compare in the unit of the source
    for report in ours.fields:
        other = theirs[report.source].data
        assert len(other) == len(ours.points) > 0, report.source
        for point, number in zip(ours.points, other, strict=True):
            value = point.values[report.target]
            assert value is not None
            assert float(value / report.factor) == number, (point.source_line, report.source)
    for column in ours.aux_columns:
        other = theirs[column].data
        assert len(other) == len(ours.points), column
        for point, number in zip(ours.points, other, strict=True):
            ours_number = parse_number(point.aux[column], ours.decimal)
            assert float(ours_number) == number, (point.source_line, column)
    return ours, theirs


# --------------------------------------------------------------------------- public files


@pytest.mark.parametrize(
    ("path", "template", "rows", "flagged"),
    [
        (CA, "biologic-mpt-ca.v1.json", 204, 4),
        (CV, "biologic-mpt-cv.v1.json", 1170, 0),
        (CA_LOOPS, None, 80, 0),
    ],
    ids=["ca-dot", "cv-comma", "ca-loops-comma"],
)
def test_public_files_agree(path: Path, template: str | None, rows: int, flagged: int) -> None:
    ours, theirs = _assert_same(path, load_template(TEMPLATES / template) if template else None)
    assert ours.status is (Status.NEEDS_REVIEW if flagged else Status.CONVERTED)
    assert ours.flagged_points == len(ours.problems) == flagged
    assert len(ours.points) == rows
    assert theirs.reader.ec_technique == read_file(path).meta["Technique"].value
    header_line = read_file(path).blocks[0].header_line
    assert theirs.reader.N_header_lines == header_line


def test_truncated_file_is_only_reported_by_labcsv(tmp_path: Path) -> None:
    data = CA_LOOPS.read_bytes()
    path = tmp_path / "cut.mpt"
    path.write_bytes(data[: data.rindex(b"\r\n")])
    ours, theirs = _assert_same(path)
    assert len(theirs["time/s"].data) == 79
    assert ours.status is Status.NEEDS_REVIEW


# --------------------------------------------------------------------------- generated files

values = st.decimals(min_value=Decimal("-10"), max_value=Decimal("10"), places=9)
TECHNIQUES = [
    "Cyclic Voltammetry",
    "Cyclic Voltammetry Advanced",
    "Chronoamperometry / Chronocoulometry",
]
steps = st.decimals(min_value=Decimal("0.0001"), max_value=Decimal("5"), places=4)


@st.composite
def mpt_files(draw: st.DrawFn) -> str:
    mark = draw(st.sampled_from([".", ","]))
    current = draw(st.sampled_from(["I/mA", "<I>/mA"]))
    columns = ["mode", "error", "time/s", "control/V", "Ewe/V", current, "cycle number"]
    columns = draw(st.permutations(columns))

    def sci(value: Decimal) -> str:
        return format(value, ".15E").replace(".", mark)

    preamble = [
        "",
        draw(st.sampled_from(TECHNIQUES)),
        "",
        "User : ",
        "Acquisition started on : 01/02/2027 12:00:00",
        "Ei (V)".ljust(20) + f"0{mark}100".ljust(20),
        "vs.".ljust(20) + "Ref".ljust(20),
        "",
    ]
    lines = ["EC-Lab ASCII FILE", f"Nb header lines : {len(preamble) + 3}", *preamble]
    lines.append("\t".join(columns) + draw(st.sampled_from(["", "\t"])))
    t = Decimal(0)
    for _ in range(draw(st.integers(1, 12))):
        t += draw(steps)
        cells = {
            "mode": "2",
            "error": draw(st.sampled_from(["0", "0", "1"])),
            "time/s": sci(t),
            "control/V": sci(draw(values)),
            "Ewe/V": sci(draw(values)),
            current: sci(draw(values)),
            "cycle number": sci(Decimal(draw(st.integers(1, 3)))),
        }
        lines.append("\t".join(cells[c] for c in columns))
    return draw(st.sampled_from(["\n", "\r\n"])).join(lines)


@settings(suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(mpt_files())
def test_generated_files_agree(tmp_path: Path, text: str) -> None:
    path = tmp_path / "generated.mpt"
    path.write_bytes(text.encode("cp1252"))
    ours, _ = _assert_same(path)
    flagged = sum(p.aux["error"] == "1" for p in ours.points)
    assert ours.flagged_points == len(ours.problems) == flagged
    assert ours.status is (Status.NEEDS_REVIEW if flagged else Status.CONVERTED)
