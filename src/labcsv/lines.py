"""Line accounting: every source line ends up in exactly one class. Issue #7."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from enum import Enum


class LineKind(str, Enum):
    HEADER = "header"
    META = "meta"
    BLANK = "blank"
    DATA = "data"
    ISSUE = "issue"


@dataclass(frozen=True)
class SourceLine:
    number: int  # 1-based
    raw: str  # exact text without the line terminator
    kind: LineKind
    block_id: str | None = None
    reason: str | None = None  # set when kind is ISSUE


@dataclass(frozen=True)
class LineCounts:
    total: int  # lines in the source text
    header: int
    meta: int
    blank: int
    data: int
    issue: int
    numbered: bool = True  # classified lines are numbered 1, 2, ... without gaps

    def is_complete(self) -> bool:
        """True when every source line was classified exactly once."""
        classified = self.header + self.meta + self.blank + self.data + self.issue
        return self.numbered and self.total == classified


def count_lines(lines: Iterable[SourceLine], total: int | None = None) -> LineCounts:
    """Count classified lines.

    ``total`` is the number of lines in the source, counted by the caller
    independently of the classification. Without it, only the numbering
    (1, 2, ... with no gap or repeat) can show that a line was skipped.
    """
    lines = list(lines)
    tally = Counter(line.kind for line in lines)
    numbers = [line.number for line in lines]
    return LineCounts(
        total=len(lines) if total is None else total,
        header=tally[LineKind.HEADER],
        meta=tally[LineKind.META],
        blank=tally[LineKind.BLANK],
        data=tally[LineKind.DATA],
        issue=tally[LineKind.ISSUE],
        numbered=numbers == list(range(1, len(numbers) + 1)),
    )
