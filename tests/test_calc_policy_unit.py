"""Calculation guards and policy outcomes on synthetic issuers (no case data needed)."""

from __future__ import annotations

from decimal import Decimal

import pytest

from verinote.calculate import Calculator, MetricError, div, metric_key, registry_ids
from verinote.models import (
    Citation,
    ComplianceStatus,
    ExtractedFieldRecord,
    MetricException,
    OverallStatus,
    ValidationStatus,
)
from verinote.policy import PolicyEngine, overall_status

S = ComplianceStatus


def rec(name, value, period="OFFER", unit=None, status=ValidationStatus.VERIFIED, note=None):
    return ExtractedFieldRecord(
        field_name=name, value=value, unit=unit, period=period, source_file="x.pdf", page_or_section="p. 1",
        confidence=Decimal("0.97"), validation_status=status, note=note, record_id=f"F_{name}_{period}",
        citation=Citation(doc_id="RHP-test", source_file="x.pdf", pdf_page=1, quote=str(value)))


def issuer(price_lower=665, price_upper=700, post=57_282_100, pats=("68.5", "72.7", "50.9"), rating="Crisil BBB+",
           outlook="Stable", instrument="Issuer rating"):
    D = Decimal
    f = [rec("price_band_lower", D(price_lower)), rec("price_band_upper", D(price_upper)),
         rec("anchor_allocation_price", D(price_upper)), rec("pre_issue_shares", D(post)),
         rec("post_issue_shares", D(post)), rec("fresh_issue_shares", D(0)), rec("fresh_issue_amount", D(0)),
         rec("ofs_shares", D(12_000_000)), rec("shares_anchor", D(3_600_000)),
         rec("shares_employee_reservation", D(0)), rec("employee_discount", D(0)),
         rec("credit_rating_long_term", rating, "AS_OF"), rec("credit_rating_outlook", outlook, "AS_OF"),
         rec("credit_rating_instrument", instrument, "AS_OF")]
    for p, v in zip(("FY2024", "FY2025", "FY2026"), pats):
        f += [rec("pat", D(v), p), rec("revenue_from_operations", D(400), p), rec("total_income", D(410), p),
              rec("ebitda", D(100), p), rec("total_equity", D(500), p), rec("total_borrowings", D(100), p),
              rec("cash_and_equivalents", D(50), p), rec("eps_diluted", D("8.88"), p), rec("operating_cash_flow", D(40), p),
              rec("total_assets", D(800), p), rec("total_liabilities", D(300), p)]
    return f


def _run(fields):
    metrics = Calculator(fields).run()
    tests = PolicyEngine(fields, metrics).run()
    return metrics, {t.rule_id: t for t in tests}, tests


def test_division_guards():
    with pytest.raises(MetricError) as e:
        div(Decimal(1), Decimal(0))
    assert e.value.code == MetricException.DIV_ZERO
    with pytest.raises(MetricError) as e:
        div(Decimal(1), Decimal(-2), neg_denom=True)
    assert e.value.code == MetricException.NEG_DENOM


def test_every_registry_metric_is_implemented():
    import inspect

    import verinote.calculate as c

    src = inspect.getsource(c)
    missing = [m for m in registry_ids() if f'"{m}"' not in src]
    assert not missing


def test_missing_input_is_reported_not_guessed():
    fields = [f for f in issuer() if f.field_name != "post_issue_shares"]
    metrics, _, _ = _run(fields)
    mc = {metric_key(m.metric, m.period, m.price_basis, m.scenario): m for m in metrics}["market_cap_post|lower_band"]
    assert mc.result is None and mc.exception_status == MetricException.MISSING_INPUT


def test_market_cap_exact_decimal():
    metrics, _, _ = _run(issuer())
    mc = {metric_key(m.metric, m.period, m.price_basis, m.scenario): m for m in metrics}["market_cap_post|lower_band"]
    assert mc.result == Decimal(57_282_100 * 665) / Decimal(10) ** 7  # 3,809.259650 exactly
    assert mc.lineage["post_issue_shares"].startswith("field:")


def test_mcap_below_minimum_fails():
    # 30,000,000 shares × ₹633.33 ≈ ₹1,900 cr at both ends of the band
    _, t, _ = _run(issuer(price_lower=630, price_upper=633, post=30_000_000))
    assert t["mcap_min"].status == S.FAIL


def test_mcap_conditional_between_bands_shows_break_even():
    _, t, _ = _run(issuer(price_lower=650, price_upper=700, post=30_000_000))  # 1,950 / 2,100 cr
    assert t["mcap_min"].status == S.CONDITIONAL and "Break-even price ₹666.67" in t["mcap_min"].reviewer_note


def test_unknown_rating_needs_manual_review():
    fields = [f for f in issuer() if not f.field_name.startswith("credit_rating")]
    _, t, _ = _run(fields)
    assert t["rating_min"].status == S.MANUAL_REVIEW


def test_rating_below_minimum_fails_and_negative_outlook_fails():
    assert _run(issuer(rating="Crisil BB+"))[1]["rating_min"].status == S.FAIL
    assert _run(issuer(outlook="Negative"))[1]["rating_min"].status == S.FAIL


def test_bank_facility_rating_passes_with_visible_basis():
    t = _run(issuer(instrument="Bank loan facilities"))[1]["rating_min"]
    assert t.status == S.PASS and "bank-loan rating" in t.reviewer_note


def test_loss_year_fails_profitability():
    assert _run(issuer(pats=("10", "-5", "20")))[1]["profitability"].status in (S.FAIL, S.MANUAL_REVIEW)


def test_free_float_conditional_when_anchor_exclusion_breaches():
    fields = [f for f in issuer() if f.field_name not in ("ofs_shares", "shares_anchor")]
    fields += [rec("ofs_shares", Decimal(7_000_000)), rec("shares_anchor", Decimal(2_000_000))]  # 12.2% / 8.7%
    assert _run(fields)[1]["free_float_min"].status == S.CONDITIONAL


def test_industry_group_defaults_to_manual_review_and_overall_blocked():
    _, t, tests = _run(issuer())
    assert t["industry_group_allotment_max"].status == S.MANUAL_REVIEW
    summary = overall_status(tests)
    assert summary["overall"] == OverallStatus.BLOCKED_MANUAL_REVIEW.value
    assert summary["attestations"]["pending"] > 0


def test_attestations_clear_the_attestation_block():
    fields = issuer()
    metrics = Calculator(fields).run()
    pending = [t for t in PolicyEngine(fields, metrics).run() if t.requires_attestation]
    att = {t.rule_id: {"by": "Reviewer A", "at": "2026-12-19T10:00:00+00:00", "note": "checked"} for t in pending}
    tests = PolicyEngine(fields, metrics, attestations=att).run()
    att_tests = [t for t in tests if t.requires_attestation]
    assert all(t.attested_by == "Reviewer A" for t in att_tests)
    # A confirmation cannot settle a condition whose internal threshold is not configured (e.g. track-record years
    # when only the committed example policy file is present): those stay MANUAL_REVIEW.
    for t in att_tests:
        expected = S.MANUAL_REVIEW if "not configured" in (t.reviewer_note or "") else S.PASS
        assert t.status == expected, t.rule_id
    assert any(t.status == S.PASS for t in att_tests)


def test_breach_dominates_conditional_once_unblocked():
    _, _, tests = _run(issuer(price_lower=630, price_upper=633, post=30_000_000))
    assert overall_status(tests)["status_if_unblocked"] == OverallStatus.POLICY_BREACH.value


def test_scenario_statuses_show_holding_passing_under_oversubscription():
    D = Decimal
    fields = issuer() + [rec("existing_holding_shares", D(0), "AS_OF"), rec("proposed_application_amount", D(600)),
                         rec("lot_size", D(21)), rec("max_bid_qty_qib", D(9_000_000)),
                         rec("oversubscription_scenarios", ["25", "50"])]
    _metrics, t, tests = _run(fields)
    hold = t["bank_holding_max"]
    assert hold.status == S.CONDITIONAL  # ₹600 cr at ₹700 ≈ 8.57 mn shares ≈ 15% if fully allotted
    assert hold.scenarios["oversub_25x"]["status"] == "PASS"
    by = overall_status(tests)["by_scenario"]
    assert list(by) == ["oversub_25x", "oversub_50x"]
    assert "bank_holding_max" in by["oversub_25x"]["changed"]
    assert by["oversub_25x"]["conditional"] == ["stop_loss"]
