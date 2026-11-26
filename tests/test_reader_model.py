"""Shared reader data model (readers/base.py)."""

from __future__ import annotations

from pathlib import Path

import pytest

from labcsv.lines import LineKind, SourceLine, count_lines
from labcsv.readers.base import Block, ParsedFile, RawCell, RawRow


def _block(**kw: object) -> Block:
    args: dict[str, object] = {
        "id": "0",
        "header_line": 1,
        "columns": ("t/s", "E/V", "I/A"),
        "units": None,
        "unit_line": None,
        "rows": (
            RawRow(line=2, cells=("0.0", "0.100", "-0.000800")),
            RawRow(line=3, cells=("0.5", "0.200")),  # short row
        ),
    }
    args.update(kw)
    return Block(**args)  # type: ignore[arg-type]


def test_column_keeps_source_line_and_marks_short_rows() -> None:
    cells = _block().column("I/A")
    assert cells == [RawCell(text="-0.000800", line=2, column=2), None]


def test_column_unknown_name() -> None:
    with pytest.raises(KeyError, match="I/mA"):
        _block().column("I/mA")


def test_duplicate_column_names_rejected() -> None:
    with pytest.raises(ValueError, match="duplicate"):
        _block(columns=("t", "t", "I"))


def test_unit_row_length_must_match() -> None:
    with pytest.raises(ValueError, match="units"):
        _block(units=("s", "V"), unit_line=2)


def test_parsed_file_counts_and_block_lookup() -> None:
    lines = (
        SourceLine(1, "t/s,E/V,I/A", LineKind.HEADER),
        SourceLine(2, "0.0,0.100,-0.000800", LineKind.DATA, block_id="0"),
        SourceLine(3, "0.5,0.200", LineKind.ISSUE, block_id="0", reason="short row"),
        SourceLine(4, "", LineKind.BLANK),
    )
    pf = ParsedFile(
        path=Path("x.csv"),
        reader="generic",
        encoding="utf-8",
        has_bom=False,
        delimiter=",",
        decimal=".",
        lines=lines,
        blocks=(_block(),),
    )
    counts = pf.counts()
    assert counts == count_lines(lines)
    assert (counts.total, counts.header, counts.data, counts.issue, counts.blank) == (4, 1, 1, 1, 1)
    assert counts.is_complete()
    assert pf.block("0").id == "0"
    with pytest.raises(KeyError):
        pf.block("CURVE")
