"""Unit table (issue #8). Expected values are written by hand."""

from __future__ import annotations

from decimal import Decimal

import pytest

from labcsv.units import (
    MICRO,
    InexactConversion,
    UnknownUnit,
    factor,
    is_known,
    normalize_unit,
    split_reference,
    to_si,
    unit_from_header,
)

D = Decimal
MU = chr(0x3BC)  # GREEK SMALL LETTER MU


@pytest.mark.parametrize(
    ("quantity", "unit", "expected"),
    [
        ("time", "s", D(1)),
        ("time", "ms", D("0.001")),
        ("time", f"{MICRO}s", D("0.000001")),
        ("time", "min", D(60)),
        ("time", "h", D(3600)),
        ("potential", "V", D(1)),
        ("potential", "mV", D("0.001")),
        ("current", "A", D(1)),
        ("current", "mA", D("0.001")),
        ("current", f"{MICRO}A", D("0.000001")),
        ("current", f"{MU}A", D("0.000001")),  # Greek mu
        ("current", "uA", D("0.000001")),  # ASCII u
        ("current", "nA", D("0.000000001")),
        ("current", "pA", D("0.000000000001")),
        ("current", "[mA]", D("0.001")),
        ("current", " (A) ", D(1)),
    ],
)
def test_factor(quantity: str, unit: str, expected: Decimal) -> None:
    assert factor(quantity, unit) == expected


@pytest.mark.parametrize(
    ("quantity", "unit"),
    [("current", "V"), ("current", "MA"), ("current", "a"), ("potential", "mv"), ("time", "u")],
)
def test_unknown_unit_is_rejected(quantity: str, unit: str) -> None:
    with pytest.raises(UnknownUnit):
        factor(quantity, unit)


def test_unknown_quantity() -> None:
    with pytest.raises(ValueError, match="unknown quantity"):
        factor("charge", "C")


def test_is_known() -> None:
    assert is_known("current", "uA")
    assert not is_known("current", "mV")


@pytest.mark.parametrize(
    ("value", "quantity", "unit", "expected"),
    [
        # Demo A, middle point: 500 ms, 200 mV, -0,400 mA
        (D("500"), "time", "ms", D("0.5")),
        (D("200"), "potential", "mV", D("0.2")),
        (D("-0.400"), "current", "mA", D("-0.0004")),
        # Demo A run3: -8.00E+02 uA
        (D("-8.00E+02"), "current", f"{MICRO}A", D("-0.0008")),
        # Gamry chronoamperometry, line 67
        (D("-2.34197E-8"), "current", "A", D("-2.34197E-8")),
        (D("2"), "time", "min", D("120")),
    ],
)
def test_to_si(value: Decimal, quantity: str, unit: str, expected: Decimal) -> None:
    assert to_si(value, quantity, unit) == expected


def test_to_si_never_rounds() -> None:
    with pytest.raises(InexactConversion):
        to_si(D("9" * 59), "time", "h")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (f"{MU}A", f"{MICRO}A"),
        ("uA", f"{MICRO}A"),
        ("[ mV ]", "mV"),
        ("(s)", "s"),
        ("A", "A"),
        ("u", "u"),  # a lone "u" is not a prefix
    ],
)
def test_normalize_unit(text: str, expected: str) -> None:
    assert normalize_unit(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("V vs. Ref.", ("V", "Ref.")),
        ("V vs Ag/AgCl", ("V", "Ag/AgCl")),
        ("mV", ("mV", None)),
    ],
)
def test_split_reference(text: str, expected: tuple[str, str | None]) -> None:
    assert split_reference(text) == expected


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("t/ms", "ms"),
        ("E/mV", "mV"),
        ("I / uA", f"{MICRO}A"),
        ("I [mA]", "mA"),
        ("Time (s)", "s"),
        ("Current in nA", "nA"),
        ("E/mV vs. SCE", "mV"),
        ("E/mV vs. Ag/AgCl", "mV"),
        ("E [mV vs. SCE]", "mV"),
        ("E (V vs Ag/AgCl)", "V"),
        ("E (V) vs. SCE", "V"),
        ("E vs. SCE / mV", "mV"),
        ("E vs. SCE [mV]", "mV"),
        ("E vs. Ag/AgCl (mV)", "mV"),
        ("Ewe vs. Li/Li+ / V", "V"),
        ("E vs SCE in mV", "mV"),
        ("Im", None),
        ("t", None),
    ],
)
def test_unit_from_header(name: str, expected: str | None) -> None:
    assert unit_from_header(name) == expected
