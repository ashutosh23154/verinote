from datetime import date
from decimal import Decimal

import pytest

from verinote.parse.numbers import CRORE, MILLION, caption_unit, fix_rupee, parse_date, parse_number, to_crore


@pytest.mark.parametrize("raw,expected", [
    ("17,47,83,000.00", Decimal("174783000.00")),  # Indian grouping
    ("40,097.47", Decimal("40097.47")),
    ("(177.37)", Decimal("-177.37")),
    ("−3.20", Decimal("-3.20")),
    ("20.40%", Decimal("20.40")),
    ("₹700.00", Decimal("700.00")),
])
def test_parse_number_exact(raw, expected):
    assert parse_number(raw) == expected


@pytest.mark.parametrize("raw", ["-", "[●]", "", "NA", "Nil", "abc"])
def test_parse_number_blank_or_placeholder(raw):
    assert parse_number(raw) is None


def test_caption_units_and_conversion():
    assert caption_unit("(in ₹ million, except per share data)")[0] == "INR_million"
    assert caption_unit("(₹ in lakhs)") is None or caption_unit("(in ₹ lakhs)")[0] == "INR_lakh"
    assert caption_unit("(in Rs. crore)")[0] == "INR_crore"
    assert caption_unit("Total revenue 4,690.80") is None  # never guess a unit from a number
    assert to_crore(Decimal("40097.47"), MILLION) == Decimal("4009.747")
    assert to_crore(Decimal(1), CRORE) == Decimal(1)


def test_fix_rupee_ocr_variants():
    assert fix_rupee("PRICE BAND: %665.00 TO ~700.00") == "PRICE BAND: ₹665.00 TO ₹700.00"
    assert fix_rupee("FACE VALUE OF ¥ 2 EACH") == "FACE VALUE OF ₹2 EACH"
    assert fix_rupee("growth of 20%") == "growth of 20%"  # a percent after a number is untouched


@pytest.mark.parametrize("raw,expected", [
    ("15-Oct-2026", date(2026, 10, 15)),
    ("October 14, 2026", date(2026, 10, 14)),
    ("AUGUST 14, 2026", date(2026, 8, 14)),
    ("12.10.2026", date(2026, 10, 12)),
])
def test_parse_date(raw, expected):
    assert parse_date(raw) == expected
