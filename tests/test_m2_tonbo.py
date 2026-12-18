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


# ---------------------------------------------------------------- M3 on Tonbo (public metrics only)


@pytest.fixture(scope="module")
def tonbo_calc(tonbo_reconciled):
    from verinote.calculate import Calculator, metric_key
    from verinote.policy import PolicyEngine, overall_status

    values = tonbo_reconciled["resolved"] + tonbo_reconciled["supplementary"]
    metrics = Calculator(values).run()
    tests = PolicyEngine(values, metrics).run()
    return {"m": {metric_key(x.metric, x.period, x.price_basis, x.scenario): x for x in metrics},
            "t": {t.rule_id: t for t in tests}, "summary": overall_status(tests)}


@pytest.mark.parametrize("key,expected", [
    ("market_cap_post|lower_band", "3809.25965"),
    ("market_cap_post|upper_band", "4009.747"),
    ("issue_size|upper_band", "852.09222"),
    ("issue_size|lower_band", "809.483059"),
    ("anchor_amount", "255.36091"),
    ("break_even_price_mcap", None),
])
def test_tonbo_offer_metrics(tonbo_calc, key, expected):
    m = tonbo_calc["m"][key]
    assert m.exception_status.value == "OK"
    if expected:
        assert m.result == Decimal(expected)


def test_tonbo_valuation_matches_price_band_ad(tonbo_calc):
    m = tonbo_calc["m"]
    assert m["pe|FY2026|lower_band"].result.quantize(Decimal("0.01")) == Decimal("74.89")
    assert m["pe|FY2026|upper_band"].result.quantize(Decimal("0.01")) == Decimal("78.83")
    assert m["ronw_computed|FY2026"].result.quantize(Decimal("0.0001")) == Decimal("0.0975")  # RHP 9.75%


def test_tonbo_identities_hold(tonbo_calc):
    checks = [x for x in tonbo_calc["m"].values() if x.inputs.get("_check")]
    assert len(checks) >= 6
    assert all(x.result is not None and abs(x.result) <= Decimal("0.05") for x in checks)


def test_tonbo_free_float_and_public_rules(tonbo_calc):
    m, t = tonbo_calc["m"], tonbo_calc["t"]
    assert m["free_float_primary"].result.quantize(Decimal("0.0001")) == Decimal("0.2125")
    assert m["free_float_conservative"].result.quantize(Decimal("0.0001")) == Decimal("0.1488")
    assert m["money_blocked_days"].result == 2
    for rule in ("rating_min", "mcap_min", "profitability", "free_float_min"):
        assert t[rule].status.value == "PASS", rule
        assert "p. 40" in t[rule].policy_clause
    assert t["stop_loss"].status.value == "CONDITIONAL"
    assert "bank-loan rating" in t["rating_min"].reviewer_note
    assert "loss" in t["profitability"].reviewer_note  # stub-quarter loss surfaced


def test_tonbo_overall_blocked_until_reviewer(tonbo_calc):
    s = tonbo_calc["summary"]
    assert s["overall"] == "BLOCKED_MANUAL_REVIEW"
    assert any("attestation" in r for r in s["reasons"])


# ---------------------------------------------------------------- M4 on Tonbo


def test_tonbo_outputs_parity_and_completeness(tonbo_reconciled, tonbo_calc, tmp_path):
    from verinote.calculate import Calculator
    from verinote.generate.excel import build_workbook
    from verinote.generate.icnote import build_ic_note
    from verinote.generate.parity import check_parity
    from verinote.generate.run import policy_params
    from verinote.policy import PolicyEngine, overall_status

    values = tonbo_reconciled["resolved"] + tonbo_reconciled["supplementary"]
    metrics = Calculator(values).run()
    tests = PolicyEngine(values, metrics).run()
    summary = overall_status(tests)
    parity = build_workbook("tonbo", values, metrics, tests, summary, tonbo_reconciled["exceptions"], [],
                            policy_params(), 1, tmp_path / "w.xlsx")
    res = check_parity(tmp_path / "w.xlsx", parity)
    assert res["checked"] >= 100 and res["matched"] == res["checked"], res["mismatches"][:5]
    ic = build_ic_note("tonbo", values, metrics, tests, summary, tonbo_reconciled["exceptions"], 1, tmp_path / "n.docx")
    assert ic["completeness"]["pct"] >= 90
    assert ic["guardrail_flags"] == []
