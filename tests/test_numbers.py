"""Number parsing (issue #5).

Example values are written by hand. The property tests check the central
safety rule: a cell is parsed to exactly the written number, or it raises.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from labcsv.numbers import (
    AmbiguousNumber,
    NumberParseError,
    is_number,
    parse_number,
    surely_all_numbers,
)

D = Decimal


# --------------------------------------------------------------------------- examples


@pytest.mark.parametrize(
    ("text", "decimal", "expected"),
    [
        # Gamry DTA, dot and comma exports (gamry-parser test files, line 67-68)
        ("-2.34197E-008", None, D("-2.34197E-8")),
        ("-2,00000E-008", None, D("-2.00000E-8")),
        ("1,40441E-008", ",", D("1.40441E-8")),
        ("4.99669E-001", ".", D("0.499669")),
        # Demo A, run1 (semicolon, comma decimal, ms/mV/mA)
        ("-0,400", ",", D("-0.400")),
        ("-0,400", None, D("-0.400")),  # leading zero: cannot be a thousands group
        ("500", ",", D("500")),
        # Demo A, run3 (scientific notation)
        ("-8.00E+02", None, D("-800")),
        ("0.0E+00", None, D("0")),
        # signs
        ("\u22120.8", None, D("-0.8")),  # U+2212 MINUS SIGN
        ("+0.8", None, D("0.8")),
        ("1.5E\u22123", None, D("0.0015")),  # minus sign in the exponent
        ("1,5E-004", None, D("0.00015")),
        ("1e3", None, D("1000")),
        # bare marks
        (".5", None, D("0.5")),
        ("5.", None, D("5")),
        (",5", ",", D("0.5")),
        # whitespace around the value is ignored
        ("  12.5\t", None, D("12.5")),
        # with an explicit decimal mark the thousands-like form is fine
        ("1,234", ",", D("1.234")),
        ("1.234", ".", D("1.234")),
        # more than three decimals cannot be a thousands group
        ("1,2345", None, D("1.2345")),
        ("1234,5", None, D("1234.5")),
    ],
)
def test_parse_examples(text: str, decimal: str | None, expected: Decimal) -> None:
    result = parse_number(text, decimal)  # type: ignore[arg-type]
    assert result == expected


def test_result_keeps_written_precision() -> None:
    assert str(parse_number("-0,400", ",")) == "-0.400"


@pytest.mark.parametrize(
    ("text", "readings"),
    [
        ("1,234", (D("1.234"), D("1234"))),
        ("1.234", (D("1.234"), D("1234"))),
        ("-100.000", (D("-100.000"), D("-100000"))),
        ("999,999", (D("999.999"), D("999999"))),
    ],
)
def test_ambiguous_without_decimal(text: str, readings: tuple[Decimal, Decimal]) -> None:
    with pytest.raises(AmbiguousNumber) as exc:
        parse_number(text)
    assert exc.value.readings == readings


@pytest.mark.parametrize(
    ("text", "decimal"),
    [
        ("", None),
        ("   ", None),
        ("abc", None),
        ("nan", None),
        ("inf", None),
        ("1 234", None),  # space as thousands separator
        ("1\u00a0234", None),  # no-break space as thousands separator
        ("--1", None),
        ("1e", None),
        ("e5", None),
        (".", None),
        (",", ","),
        ("1.2.3", None),
        ("1,234,567", None),  # repeated separator: thousands, not removed
        ("1,234.5", None),  # both marks
        ("1.234,5", None),
        ("1,5", "."),  # comma while decimal mark is dot
        ("1.5", ","),  # dot while decimal mark is comma
        ("1,234.5", "."),
        ("1.234,5", ","),
        ("1.5.5", "."),
        ("\uff11", None),  # full-width digit
    ],
)
def test_rejected(text: str, decimal: str | None) -> None:
    with pytest.raises(NumberParseError):
        parse_number(text, decimal)  # type: ignore[arg-type]


def test_invalid_decimal_argument() -> None:
    with pytest.raises(ValueError, match="decimal must be"):
        parse_number("1", ";")  # type: ignore[arg-type]


def test_error_carries_text_and_reason() -> None:
    with pytest.raises(NumberParseError) as exc:
        parse_number("1,5", ".")
    assert exc.value.text == "1,5"
    assert "thousands" in exc.value.reason


# --------------------------------------------------------------------------- properties

numbers = st.decimals(
    min_value=D("-1e9"), max_value=D("1e9"), allow_nan=False, allow_infinity=False
)
marks = st.sampled_from([".", ","])


@st.composite
def spelled(draw: st.DrawFn) -> tuple[Decimal, str, str]:
    """A number, one way of writing it, and the decimal mark used."""
    value = draw(numbers)
    mark = draw(marks)
    text = format(value, draw(st.sampled_from(["f", "E", "e"])))
    text = text.replace(".", mark)
    if text.startswith("-") and draw(st.booleans()):
        text = "\u2212" + text[1:]
    elif not text.startswith("-") and draw(st.booleans()):
        text = "+" + text
    return value, text, mark


@given(spelled())
def test_explicit_decimal_reads_exact_value(case: tuple[Decimal, str, str]) -> None:
    value, text, mark = case
    assert parse_number(text, mark) == value  # type: ignore[arg-type]


@given(spelled())
def test_inferred_decimal_is_exact_or_ambiguous(case: tuple[Decimal, str, str]) -> None:
    value, text, _ = case
    try:
        result = parse_number(text)
    except AmbiguousNumber as exc:
        assert value in exc.readings
    else:
        assert result == value


@given(numbers.filter(lambda v: abs(v) >= 1000), marks)
def test_thousands_separator_is_never_removed(value: Decimal, mark: str) -> None:
    grouped = format(value, ",f")  # e.g. "1,234.5"
    if mark == ",":  # European style: "1.234,5"
        grouped = grouped.translate(str.maketrans({",": ".", ".": ","}))
    for decimal in (None, mark):
        with pytest.raises(NumberParseError):
            parse_number(grouped, decimal)  # type: ignore[arg-type]


# --------------------------------------------------------------------------- is_number

cell_texts = st.one_of(
    st.text(alphabet="0123456789.,eE+-\u2212 \u00a0Na", max_size=12),
    spelled().map(lambda case: case[1]),
    st.text(max_size=6),
)


def _read(text: str, decimal: str | None) -> bool:
    """The definition of is_number(), written out with parse_number()."""
    try:
        parse_number(text, decimal)  # type: ignore[arg-type]
    except AmbiguousNumber:
        return True
    except NumberParseError:
        return False
    return True


@given(cell_texts, st.sampled_from([None, ".", ","]))
def test_is_number_agrees_with_parse_number(text: str, decimal: str | None) -> None:
    assert is_number(text, decimal) is _read(text, decimal)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("text", "any_mark", "dot", "comma"),
    [
        ("1.5", True, True, False),
        ("1,5E\u22124", True, False, True),
        ("\u22121", True, True, True),
        (" 1,234 ", True, False, True),  # ambiguous, but a number under each reading
        (".5", True, True, False),
        ("5,", True, False, True),
        ("1.234,5", False, False, False),
        ("1.2.3", False, False, False),
        (".", False, False, False),
        ("", False, False, False),
        ("NaN", False, False, False),
        ("1E", False, False, False),
        ("\uff11", False, False, False),  # full-width digit
        ("1E999999999", True, True, True),  # nine exponent digits: left to parse_number
    ],
)
def test_is_number(text: str, any_mark: bool, dot: bool, comma: bool) -> None:
    assert (is_number(text), is_number(text, "."), is_number(text, ",")) == (any_mark, dot, comma)


@given(st.lists(cell_texts, max_size=5))
def test_surely_all_numbers_is_never_wrong(cells: list[str]) -> None:
    if surely_all_numbers(cells):
        assert all(_read(c, None) for c in cells)
