"""Exact number, unit and date parsing. Never infers a unit from a number's size."""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

CRORE = Decimal(10) ** 7
MILLION = Decimal(10) ** 6
LAKH = Decimal(10) ** 5

# Rupee sign as OCR tends to read it before a digit.
_RUPEE_OCR = re.compile(r"(?:[%¥@¢€$#“\"ζ₹~]|Rs\.?|INR|`)\s?(?=\d)")


def fix_rupee(text: str) -> str:
    return _RUPEE_OCR.sub("₹", text)


def parse_number(raw: str) -> Decimal | None:
    """'17,47,83,000.00' -> 174783000.00; '(3.20)' -> -3.20; '-' or '[●]' -> None. Grouping may be Indian or Western."""
    s = raw.strip().replace("₹", "").replace("\u2212", "-").strip()
    if s in {"", "-", "–", "—", "[●]", "[•]", "NA", "N.A.", "Nil", "NIL"}:
        return None
    neg = s.startswith("(") and s.endswith(")")
    s = s.strip("()").replace(",", "").replace(" ", "")
    s = s.removesuffix("%")
    try:
        v = Decimal(s)
    except InvalidOperation:
        return None
    return -v if neg else v


# Caption units → multiplier to rupees. Read from table captions only.
_UNIT_PATTERNS = [
    (re.compile(r"in\s*(₹|rs\.?|inr)?\s*crores?", re.IGNORECASE), "INR_crore", CRORE),
    (re.compile(r"in\s*(₹|rs\.?|inr)?\s*millions?", re.IGNORECASE), "INR_million", MILLION),
    (re.compile(r"in\s*(₹|rs\.?|inr)?\s*lakhs?|in\s*(₹|rs\.?|inr)?\s*lacs?", re.IGNORECASE), "INR_lakh", LAKH),
]


def caption_unit(caption: str) -> tuple[str, Decimal] | None:
    for pat, name, mult in _UNIT_PATTERNS:
        if pat.search(caption):
            return name, mult
    return None


def to_crore(value: Decimal, multiplier: Decimal) -> Decimal:
    return value * multiplier / CRORE


_MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]


def parse_date(raw: str) -> date | None:
    s = re.sub(r"\s+", " ", raw.strip().strip(".,"))
    for fmt in ("%d-%b-%Y", "%B %d, %Y", "%b %d, %Y", "%d %B %Y", "%d %b %Y", "%d.%m.%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(s.title() if fmt.startswith(("%B", "%b", "%d %B", "%d %b", "%d-%b")) else s,
                                     fmt).date()
        except ValueError:
            continue
    return None
