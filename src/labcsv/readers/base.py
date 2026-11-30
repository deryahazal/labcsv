"""Data model shared by all readers.

A reader only *splits and classifies* text. It never converts cells to
numbers and never applies units: every cell stays the exact source text,
tied to its 1-based source line. Number parsing (``labcsv.numbers``) and unit
conversion (``labcsv.units``) happen later, in one place, in ``labcsv.convert``.
This keeps the ``source_line`` link intact from input to output and puts every
ambiguity decision in one module.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from labcsv.lines import LineCounts, SourceLine, count_lines
from labcsv.numbers import DecimalMark


@dataclass(frozen=True)
class RawCell:
    """One cell as written in the source file."""

    text: str
    line: int  # 1-based source line
    column: int  # 0-based column index inside its row


@dataclass(frozen=True)
class RawRow:
    """One data row. ``cells`` may be shorter or longer than the header."""

    line: int  # 1-based source line
    cells: tuple[str, ...]


@dataclass(frozen=True)
class MetaValue:
    """A metadata value read from the file, with where it came from."""

    value: str
    line: int  # 1-based source line


@dataclass(frozen=True)
class Block:
    """One table inside a file (a generic table has exactly one)."""

    id: str  # "0" for generic tables; "CURVE", "CURVE2", ... for Gamry DTA
    header_line: int | None  # None when the table has no header row
    columns: tuple[str, ...]  # header names exactly as in the source
    units: tuple[str | None, ...] | None  # from a separate unit row, if present
    unit_line: int | None
    rows: tuple[RawRow, ...]
    declared_rows: int | None = None  # e.g. Gamry "CURVE TABLE 5258"

    def __post_init__(self) -> None:
        if self.units is not None and len(self.units) != len(self.columns):
            raise ValueError(
                f"block {self.id!r}: {len(self.units)} units for {len(self.columns)} columns"
            )
        if len(set(self.columns)) != len(self.columns):
            raise ValueError(f"block {self.id!r}: duplicate column names {self.columns}")

    def column_index(self, name: str) -> int:
        """Index of a column by its exact source name."""
        try:
            return self.columns.index(name)
        except ValueError:
            raise KeyError(f"block {self.id!r} has no column {name!r}") from None

    def column(self, name: str) -> list[RawCell | None]:
        """All cells of one column in source order; ``None`` where a row is too short."""
        i = self.column_index(name)
        return [
            RawCell(text=row.cells[i], line=row.line, column=i) if i < len(row.cells) else None
            for row in self.rows
        ]


@dataclass(frozen=True)
class ParsedFile:
    """Everything a reader learned about one file, before any conversion."""

    path: Path
    reader: str  # reader name, recorded in provenance
    encoding: str
    has_bom: bool
    delimiter: str
    decimal: DecimalMark | None  # None when the file alone does not decide it
    lines: tuple[SourceLine, ...]
    blocks: tuple[Block, ...]
    meta: Mapping[str, MetaValue] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()
    ambiguities: tuple[str, ...] = ()  # decisions the file alone cannot make
    line_ending: str = "LF"
    # Number of lines in the decoded source text, counted independently of
    # ``lines`` so that a reader that skips a line is caught.
    source_lines: int | None = None

    def counts(self) -> LineCounts:
        return count_lines(self.lines, self.source_lines)

    def block(self, block_id: str) -> Block:
        for b in self.blocks:
            if b.id == block_id:
                return b
        raise KeyError(f"no block {block_id!r} in {self.path.name}")


class Reader(Protocol):
    """Interface every format reader implements."""

    name: str

    def can_read(self, head: str) -> bool:
        """Cheap check on the first few kilobytes of decoded text."""
        ...

    def read(self, path: Path) -> ParsedFile:
        """Split and classify the whole file. Must not convert any values."""
        ...
