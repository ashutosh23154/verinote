"""M2 on the Tonbo package: RHP extraction, reconciliation and derived fields. Public RHP facts only."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from verinote.models import ExceptionCategory, ValidationStatus

pytestmark = pytest.mark.needs_data


def _v(rc, name, period="OFFER"):
    r = rc["by"].get((name, period))
    assert r is not None, f"{name}[{period}] not reconciled"
    return r


@pytest.mark.parametrize("field,period,value,printed_page", [
    ("revenue_from_operations", "FY2026", "362.648", 89),
    ("pat", "FY2026", "50.880", 89),
    ("pat", "FY2024", "68.543", 89),
    ("pat", "STUB_JUN2026", "-17.737", 89),
    ("total_equity", "FY2026", "553.159", None),
    ("eps_diluted", "FY2026", "8.88", None),
    ("ebitda", "FY2026", "104.618", None),
])
def test_restated_financials(tonbo_reconciled, field, period, value, printed_page):
    r = _v(tonbo_reconciled, field, period)
    assert r.value == Decimal(value) and r.unit in ("INR_crore", "INR")
    assert r.citation and r.citation.quote
    if printed_page:
        assert r.citation.printed_page == str(printed_page)


def test_offer_structure(tonbo_reconciled):
    rc = tonbo_reconciled
    assert _v(rc, "ofs_shares").value == 12174046
    assert _v(rc, "fresh_issue_shares").value == 0
    assert _v(rc, "pre_issue_shares").value == _v(rc, "post_issue_shares").value == 57282100
    sellers = _v(rc, "selling_shareholders").value
    assert len(sellers) == 13 and sum(s["offered_shares"] for s in sellers) == 12174046


def test_price_band_corroborated_across_exchange_and_ads(tonbo_reconciled):
    lo = _v(tonbo_reconciled, "price_band_lower")
    assert lo.value == 665 and lo.validation_status == ValidationStatus.CORROBORATED


def test_dates(tonbo_reconciled):
    assert _v(tonbo_reconciled, "allotment_date").value == date(2026, 10, 21)
    assert _v(tonbo_reconciled, "listing_date").value == date(2026, 10, 23)


def test_derived_holdings(tonbo_reconciled):
    rc = tonbo_reconciled
    assert _v(rc, "promoter_shares_pre").value == 10642300
    post = _v(rc, "promoter_shares_post")
    assert post.value == 8342600 and post.method.value == "derived" and "DERIVED" in post.note
    assert _v(rc, "locked_in_shares_post").value == 57282100 - 12174046 - 2400000 - 640000


def test_narrative_headings(tonbo_reconciled):
    rc = tonbo_reconciled
    strengths = _v(rc, "competitive_strengths").value
    assert any("proprietary technologies" in s for s in strengths)
    assert not any(s.lower().startswith(("months", "particulars")) for s in strengths)
    assert len(_v(rc, "business_strategies").value) == 4
    assert len(_v(rc, "risk_factors").value) == 10
    peers = _v(rc, "peer_comparison", "AS_OF").value
    assert {p["company"] for p in peers} >= {"Data Patterns (India) Limited", "Bharat Electronics Limited"}


def test_no_unresolved_conflicts_and_every_value_cited(tonbo_reconciled):
    rc = tonbo_reconciled
    cats = {e.category for e in rc["exceptions"]}
    assert ExceptionCategory.CONFLICTING_VALUES not in cats and ExceptionCategory.UNIT_MISMATCH not in cats
    valued = [r for r in rc["resolved"] if r.value is not None]
    assert all(r.citation is not None for r in valued)


def test_missing_is_flagged_never_invented(tonbo_reconciled):
    rc = tonbo_reconciled
    for name, period in [("nav_per_share", "FY2025"), ("subscription_by_category", "AS_OF")]:
        r = _v(rc, name, period)
        assert r.value is None and r.validation_status == ValidationStatus.MISSING
    subjects = {e.subject for e in rc["exceptions"] if e.category == ExceptionCategory.MISSING_FIELD}
    assert "nav_per_share[FY2025]" in subjects
