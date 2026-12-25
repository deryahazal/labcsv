"""Number parsing with an explicit decimal mark and ambiguity detection.

Issue #5. Rules (docs/data-contract.md):

- accept ASCII hyphen-minus and U+2212 MINUS SIGN as the negative sign,
  also in the exponent;
- accept scientific notation, also with a comma decimal mark (``1,5E-004``);
- never strip a thousands separator: a cell that contains one is rejected
  unless a later, explicit decision handles it;
- a value such as ``1,234`` whose meaning depends on the decimal mark raises
  :class:`AmbiguousNumber` unless the caller passes ``decimal``;
- an exponent of more than six digits raises :class:`NumberOutOfRange`.

The safety property tested in ``tests/test_numbers.py``: for any number written
in any supported spelling, :func:`parse_number` either returns exactly that
number or raises. It never returns a different number.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from decimal import Decimal
from typing import Literal

DecimalMark = Literal[".", ","]
DECIMAL_MARKS: tuple[DecimalMark, ...] = (".", ",")
OTHER_MARK: dict[DecimalMark, DecimalMark] = {".": ",", ",": "."}

MINUS_SIGNS = frozenset({"-", "\u2212"})

_CELL = re.compile(
    r"""
    (?P<sign>[+\-\u2212])?
    (?P<mantissa>[0-9.,]+)
    (?:[eE](?P<exp_sign>[+\-\u2212])?(?P<exp>[0-9]+))?
    """,
    re.VERBOSE,
)
# A mantissa that could also be read as an integer with one thousands separator.
_THOUSANDS_LIKE = re.compile(r"[1-9][0-9]{0,2}[.,][0-9]{3}")
_PLAIN = re.compile(r"[0-9]*\.?[0-9]*")
# The spelling of a number under at least one decimal mark: a digit, at most one
# separator, an optional exponent.
_NUMBER = re.compile(r"[+\-\u2212]?(?:[0-9]+(?:[.,][0-9]*)?|[.,][0-9]+)(?:[eE][+\-\u2212]?[0-9]+)?")
# A number with thousands separators: "1,234.5", "9.999.999", "1 234,5". These
# are never read; the pattern only tells that a text may be meant as a number.
_GROUPED = re.compile(
    r"[+\-\u2212]?[0-9]{1,3}(?P<group>[.,' \u00a0\u2019\u202f])[0-9]{3}(?:(?P=group)[0-9]{3})*"
    r"(?:(?!(?P=group))(?P<mark>[.,])[0-9]*)?(?:[eE][+\-\u2212]?[0-9]+)?"
)
# Decimal refuses exponents beyond a limit that depends on the platform (about
# 4E+8 or 1E+18). This one is the same everywhere and far below both.
_MAX_EXPONENT_DIGITS = 6


class NumberParseError(ValueError):
    """The cell is not a number under the given settings."""

    def __init__(self, text: str, reason: str) -> None:
        super().__init__(f"{text!r}: {reason}")
        self.text = text
        self.reason = reason


class AmbiguousNumber(NumberParseError):
    """The cell has more than one valid numeric reading.

    ``readings`` holds both candidates: first with the mark read as a decimal
    mark, second with it read as a thousands separator.
    """

    def __init__(self, text: str, readings: tuple[Decimal, Decimal]) -> None:
        super().__init__(
            text,
            f"ambiguous: {readings[0]} (decimal mark) or {readings[1]} "
            "(thousands separator); set the decimal mark explicitly",
        )
        self.readings = readings


class NumberOutOfRange(NumberParseError):
    """The cell is written like a number, but its exponent is too long to read."""


def parse_number(text: str, decimal: DecimalMark | None = None) -> Decimal:
    """Parse one cell into an exact :class:`~decimal.Decimal`.

    ``decimal`` is the decimal mark decided by a template, profile or user.
    With ``decimal=None`` the mark is inferred only when the cell allows a
    single reading.

    Surrounding whitespace is ignored. Empty cells are *not* numbers; callers
    must handle missing values before calling this function.
    """
    if decimal not in (None, ".", ","):
        raise ValueError(f"decimal must be '.', ',' or None, not {decimal!r}")

    stripped = text.strip()
    if not stripped:
        raise NumberParseError(text, "empty cell")

    m = _CELL.fullmatch(stripped)
    if m is None:
        raise NumberParseError(text, "not a number")
    mantissa = m["mantissa"]
    has_exponent = m["exp"] is not None
    dots, commas = mantissa.count("."), mantissa.count(",")

    if decimal is not None:
        other = "," if decimal == "." else "."
        if other in mantissa:
            raise NumberParseError(
                text,
                f"contains {other!r} while the decimal mark is {decimal!r}; "
                "thousands separators are not removed automatically",
            )
        if mantissa.count(decimal) > 1:
            raise NumberParseError(text, f"more than one {decimal!r}")
        mark: str | None = decimal
    else:
        if dots and commas:
            raise NumberParseError(
                text, "contains both '.' and ','; thousands separators are not removed"
            )
        if dots > 1 or commas > 1:
            raise NumberParseError(text, "repeated separator; thousands separators are not removed")
        mark = "." if dots else ("," if commas else None)
        if mark is not None and not has_exponent and _THOUSANDS_LIKE.fullmatch(mantissa):
            sign = _sign(m["sign"])
            as_decimal = Decimal(sign + mantissa.replace(mark, "."))
            as_thousands = Decimal(sign + mantissa.replace(mark, ""))
            raise AmbiguousNumber(text, (as_decimal, as_thousands))

    plain = mantissa.replace(mark, ".") if mark else mantissa
    if not _PLAIN.fullmatch(plain) or not any(c.isdigit() for c in plain):
        raise NumberParseError(text, "not a number")

    if has_exponent and len(m["exp"].lstrip("0")) > _MAX_EXPONENT_DIGITS:
        raise NumberOutOfRange(text, "exponent out of range")

    literal = _sign(m["sign"]) + plain
    if has_exponent:
        literal += "E" + _sign(m["exp_sign"]) + m["exp"]
    return Decimal(literal)


def is_number(text: str, decimal: DecimalMark | None = None) -> bool:
    """True if the cell is written like a number.

    These are the cells that :func:`parse_number` reads, finds ambiguous or
    finds out of range. Format detection asks this about every cell of a file,
    so it is one pattern match and builds no value.
    """
    if _NUMBER.fullmatch(text.strip()) is None:
        return False
    return decimal is None or OTHER_MARK[decimal] not in text


def may_be_reading(text: str, decimal: DecimalMark | None = None) -> bool:
    """Like :func:`is_number`, but also true for a number with thousands separators.

    Such a cell is never read as a value. This is for texts that are set aside,
    to tell whether they could have been a reading.
    """
    if is_number(text, decimal):
        return True
    m = _GROUPED.fullmatch(text.strip())
    if m is None:
        return False
    return decimal is None or (m["group"] != decimal and m["mark"] in (None, decimal))


def all_numbers(cells: Iterable[str]) -> bool:
    """:func:`is_number` for every cell, much faster than one by one."""
    return all(map(_NUMBER.fullmatch, map(str.strip, cells)))


def _sign(symbol: str | None) -> str:
    return "-" if symbol in MINUS_SIGNS else ""
