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
    total: int
    header: int
    meta: int
    blank: int
    data: int
    issue: int

    def is_complete(self) -> bool:
        """True when every line was classified exactly once."""
        return self.total == self.header + self.meta + self.blank + self.data + self.issue


def count_lines(lines: Iterable[SourceLine]) -> LineCounts:
    """Count classified lines; ``total`` is the number of lines seen."""
    tally = Counter(line.kind for line in lines)
    return LineCounts(
        total=sum(tally.values()),
        header=tally[LineKind.HEADER],
        meta=tally[LineKind.META],
        blank=tally[LineKind.BLANK],
        data=tally[LineKind.DATA],
        issue=tally[LineKind.ISSUE],
    )
