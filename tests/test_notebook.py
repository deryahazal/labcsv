"""examples/quickstart.ipynb must run, and its saved outputs must be current.

The code cells run in order in one namespace, from the examples folder as a
reader would start Jupyter. The printed text of every cell is compared with
the output saved in the notebook, so a change in LabCSV that alters what the
notebook shows fails here until the notebook is run again.
"""

from __future__ import annotations

import contextlib
import io
import json
import warnings
from pathlib import Path
from typing import Any

import pytest

NOTEBOOK = Path(__file__).resolve().parents[1] / "examples" / "quickstart.ipynb"


def _saved_text(cell: dict[str, Any]) -> str:
    return "".join(
        "".join(out["text"]) for out in cell["outputs"] if out["output_type"] == "stream"
    )


def test_notebook_was_run_top_to_bottom_without_errors() -> None:
    nb = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
    code = [c for c in nb["cells"] if c["cell_type"] == "code"]
    assert [c["execution_count"] for c in code] == list(range(1, len(code) + 1))
    for cell in code:
        assert all(out["output_type"] != "error" for out in cell["outputs"])


def test_notebook_runs_and_outputs_are_current(monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("pandas")
    matplotlib = pytest.importorskip("matplotlib")
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    monkeypatch.chdir(NOTEBOOK.parent)
    nb = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
    namespace: dict[str, Any] = {"__name__": "__notebook__"}
    try:
        for cell in nb["cells"]:
            if cell["cell_type"] != "code":
                continue
            source = "".join(cell["source"])
            printed = io.StringIO()
            with contextlib.redirect_stdout(printed), warnings.catch_warnings():
                warnings.filterwarnings("ignore", message=".*non-interactive.*")
                exec(compile(source, str(NOTEBOOK), "exec"), namespace)
            assert printed.getvalue() == _saved_text(cell), source
    finally:
        plt.close("all")
