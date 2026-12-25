"""Explicit unit table with exact Decimal factors. Issue #8.

Only conversions listed here are allowed; templates cannot define new units.
The micro prefix may be written as MICRO SIGN (U+00B5), GREEK SMALL LETTER MU
(U+03BC) or ``u``; all three mean the same unit.

Converting a potential never changes its reference electrode: ``V vs. Ref.``
is split into the unit ``V`` and the reference text ``Ref.``, and the
reference is recorded separately by the caller.
"""

from __future__ import annotations

import re
from decimal import Context, Decimal, Inexact, InvalidOperation

MICRO = chr(0xB5)  # canonical spelling of the micro prefix
_MICRO_VARIANTS = (chr(0xB5), chr(0x3BC), "u")

# quantity -> {canonical unit symbol: exact factor to the SI base unit}
UNITS: dict[str, dict[str, Decimal]] = {
    "time": {
        "s": Decimal(1),
        "ms": Decimal("1e-3"),
        f"{MICRO}s": Decimal("1e-6"),
        "min": Decimal(60),
        "h": Decimal(3600),
    },
    "potential": {
        "V": Decimal(1),
        "mV": Decimal("1e-3"),
        f"{MICRO}V": Decimal("1e-6"),
    },
    "current": {
        "A": Decimal(1),
        "mA": Decimal("1e-3"),
        f"{MICRO}A": Decimal("1e-6"),
        "nA": Decimal("1e-9"),
        "pA": Decimal("1e-12"),
    },
}

_BRACKETS = re.compile(r"^\[(.*)\]$|^\((.*)\)$")
_REFERENCE = re.compile(r"^(?P<unit>\S+)\s+vs\.?\s*(?P<ref>.+)$")
# "t/ms", "I [mA]", "I (mA)", "I in mA"
_HEADER_UNIT = re.compile(
    r"^.*?(?:/\s*(?P<slash>[^/\[\]()]+)|\[(?P<bracket>[^\]]+)\]|\((?P<paren>[^)]+)\)|"
    r"\s+in\s+(?P<word>\S+))\s*$"
)
# "E [mV vs. SCE]", "E (V vs Ag/AgCl)": the unit and its reference in brackets
_BRACKETED_UNIT = re.compile(r"^.*?(?:\[(?P<bracket>[^\]]+)\]|\((?P<paren>[^)]+)\))\s*$")
# " vs. Ag/AgCl" after the unit in "E/mV vs. Ag/AgCl"; the reference may contain "/"
_REFERENCE_SUFFIX = re.compile(r"\s+vs\.?\s*\S.*$")


class UnknownUnit(ValueError):
    """The unit is not in the table for this quantity."""

    def __init__(self, quantity: str, unit: str) -> None:
        known = ", ".join(UNITS.get(quantity, {})) or "none"
        super().__init__(f"unknown {quantity} unit {unit!r} (known: {known})")
        self.quantity = quantity
        self.unit = unit


# Fixed here, so that neither the platform nor a context set by the calling
# program changes a result.
_EXACT = Context(
    prec=60,
    Emin=-999_999,
    Emax=999_999,
    capitals=1,
    clamp=0,
    traps=[Inexact, InvalidOperation],
)
# Output columns are read as float64, whose normal range is about 2.2E-308 to
# 1.8E+308. Values from 1E-307 up to, but not including, 1E+308 are inside it;
# the round limits leave a small margin.
_FLOAT_EXPONENTS = range(-307, 308)


class ValueOutOfRange(ArithmeticError):
    """The SI value is too large or too small for a float64 column."""


class InexactConversion(ArithmeticError):
    """A conversion would need rounding; LabCSV never rounds silently."""


def split_reference(unit: str) -> tuple[str, str | None]:
    """``"V vs. Ref."`` -> ``("V", "Ref.")``; other units -> ``(unit, None)``."""
    m = _REFERENCE.match(unit.strip())
    if m is None:
        return unit.strip(), None
    return m["unit"], m["ref"].strip()


def normalize_unit(text: str) -> str:
    """Canonical spelling: no surrounding brackets or spaces, micro prefix as U+00B5."""
    unit = text.strip()
    m = _BRACKETS.match(unit)
    if m is not None:
        unit = (m[1] if m[1] is not None else m[2]).strip()
    if len(unit) >= 2 and unit[0] in _MICRO_VARIANTS:
        unit = MICRO + unit[1:]
    return unit


def unit_from_header(name: str) -> str | None:
    """Unit written inside a column name (``t/ms``, ``I [mA]``, ``I (mA)``), if any.

    A reference electrode is not part of the unit: ``E/mV vs. Ag/AgCl`` and
    ``E [mV vs. SCE]`` both give ``mV``.
    """
    text = name.strip()
    candidates: list[str] = []
    m = _BRACKETED_UNIT.match(text)
    if m is not None:  # "E [mV vs. SCE]", "E vs. SCE [mV]"
        candidates.append(m["bracket"] or m["paren"])
    # "E/mV vs. Ag/AgCl" without the reference, then the name as written
    # ("E vs. SCE / mV", "E vs SCE in mV").
    for variant in (_REFERENCE_SUFFIX.sub("", text), text):
        m = _HEADER_UNIT.match(variant)
        if m is not None:
            candidates.append(
                next(g for g in m.group("slash", "bracket", "paren", "word") if g is not None)
            )
    units = [normalize_unit(split_reference(c)[0]) for c in candidates]
    # A known unit wins, so "AgCl" from "E/mV vs. Ag/AgCl" is never the answer.
    known = [u for u in units if any(u in table for table in UNITS.values())]
    if known:
        return known[0]
    return units[0] if units else None


def is_known(quantity: str, unit: str) -> bool:
    return normalize_unit(unit) in UNITS.get(quantity, {})


def factor(quantity: str, unit: str) -> Decimal:
    """Exact factor that converts ``unit`` to the SI base unit of ``quantity``."""
    if quantity not in UNITS:
        raise ValueError(f"unknown quantity {quantity!r} (known: {', '.join(UNITS)})")
    try:
        return UNITS[quantity][normalize_unit(unit)]
    except KeyError:
        raise UnknownUnit(quantity, unit) from None


def to_si(value: Decimal, quantity: str, unit: str) -> Decimal:
    """Convert exactly to the SI base unit; raise instead of rounding.

    A result at or beyond the limits of a float64 column raises
    :class:`ValueOutOfRange`.
    """
    f = factor(quantity, unit)
    # Checked before the multiplication too, which can then not overflow.
    if value and abs(value.adjusted()) > 1000:
        raise _out_of_range(value, unit)
    try:
        result = _EXACT.multiply(value, f)
    except Inexact:
        raise InexactConversion(f"{value} {unit} cannot be converted exactly") from None
    if result and result.adjusted() not in _FLOAT_EXPONENTS:
        raise _out_of_range(value, unit)
    return result


def _out_of_range(value: Decimal, unit: str) -> ValueOutOfRange:
    return ValueOutOfRange(f"{value} {unit} is outside the range of the output columns")
