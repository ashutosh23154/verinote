"""Task 6 review actions on a synthetic issuer (no case data needed): override → recompute → new version, diff,
confirmations, audit chain with tamper detection, and demo-mode masking."""

from __future__ import annotations

import json
from decimal import Decimal

import pytest

from tests.test_calc_policy_unit import issuer
from verinote import review as R
from verinote.mask import MASK, Masker
from verinote.reconcile import load_all_values, write_reconciled


@pytest.fixture
def case(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "RUNS_DIR", tmp_path)
    rd = tmp_path / "syn"
    rd.mkdir()
    write_reconciled(rd, issuer(), [], [])
    R.ensure_baseline("syn", generate_outputs=False)
    return "syn"


def _metric(case, name, period=None, basis=None):
    rows = [json.loads(x) for x in (R.run_dir(case) / "metrics.jsonl").read_text().splitlines()]
    return next(r for r in rows if r["metric"] == name and r.get("period") == period and r.get("price_basis") == basis)


def test_override_requires_reason_and_reviewer(case):
    with pytest.raises(R.ReviewError):
        R.apply_override(case, "pat", "FY2026", "49", "", "Asha", generate_outputs=False)
    with pytest.raises(R.ReviewError):
        R.apply_override(case, "pat", "FY2026", "49", "checked the auditor's letter", "", generate_outputs=False)
    with pytest.raises(R.ReviewError):
        R.apply_override(case, "pat", "FY2026", "abc", "checked the auditor's letter", "Asha", generate_outputs=False)
    assert R.versions(case) == [1]


def test_override_recomputes_versions_and_keeps_original(case):
    mcap_before = Decimal(_metric(case, "market_cap_post", None, "lower_band")["result"])
    res = R.apply_override(case, "price_band_lower", "OFFER", "600", "Corrected from the addendum", "Asha",
                           generate_outputs=False)
    assert res["version"] == 2 and R.versions(case) == [1, 2]
    mcap_after = Decimal(_metric(case, "market_cap_post", None, "lower_band")["result"])
    assert mcap_after == Decimal(600) * Decimal(57_282_100) / Decimal(10_000_000)
    assert mcap_after != mcap_before
    # the extracted record is untouched; the effective one is marked OVERRIDDEN
    raw = {(r.field_name, r.period): r for r in load_all_values(R.run_dir(case), apply_overrides=False)}
    eff = {(r.field_name, r.period): r for r in load_all_values(R.run_dir(case))}
    assert raw[("price_band_lower", "OFFER")].value == Decimal(665)
    assert eff[("price_band_lower", "OFFER")].validation_status.value == "OVERRIDDEN"
    d = R.diff(case, 1, 2)
    assert [f["field"] for f in d["fields"]] == ["price_band_lower[OFFER]"]
    assert any(m["metric"] == "market_cap_post|lower_band" for m in d["metrics"])
    ev = [e for e in R.AuditLog(R.run_dir(case) / "audit.jsonl").events() if e.action == "OVERRIDE"]
    assert ev and ev[-1].before_value == "665" and ev[-1].after_value == "600" and ev[-1].version == 2


def test_override_can_flip_a_policy_rule(case):
    # ₹2,000 cr floor: 57,282,100 shares at ₹300 is ₹1,718 cr → FAIL
    R.apply_override(case, "price_band_lower", "OFFER", "300", "Stress test of the floor", "Asha",
                     generate_outputs=False)
    R.apply_override(case, "price_band_upper", "OFFER", "320", "Stress test of the floor", "Asha",
                     generate_outputs=False)
    d = R.diff(case, 1, 3)
    mc = next(p for p in d["policy"] if p["rule"] == "mcap_min")
    assert mc["before"] == "PASS" and mc["after"] == "FAIL"
    assert d["overall"]["if_unblocked_after"] == "POLICY_BREACH"


def test_revert_override(case):
    R.apply_override(case, "pat", "FY2026", "49", "Checked the auditor's letter", "Asha", generate_outputs=False)
    R.remove_override(case, "pat", "FY2026", "Original value was right", "Asha", generate_outputs=False)
    eff = {(r.field_name, r.period): r for r in load_all_values(R.run_dir(case))}
    assert eff[("pat", "FY2026")].value == Decimal("50.9")
    assert R.diff(case, 1, 3)["fields"] == []


def test_attest_moves_rule_and_counts(case):
    res = R.attest(case, "listed_registered_exchange", "Asha", "RHP cover: listing on BSE and NSE",
                   generate_outputs=False)
    t = {x["rule_id"]: x for x in map(json.loads, (R.run_dir(case) / "compliance.jsonl").read_text().splitlines())}
    assert t["listed_registered_exchange"]["status"] == "PASS"
    assert t["listed_registered_exchange"]["attested_by"] == "Asha"
    d = R.diff(case, 1, res["version"])
    assert d["overall"]["pending_after"] == d["overall"]["pending_before"] - 1
    with pytest.raises(R.ReviewError):
        R.attest(case, "not_a_rule", "Asha", "whatever reason", generate_outputs=False)


def test_audit_chain_verifies_and_detects_tampering(case):
    R.apply_override(case, "pat", "FY2026", "49", "Checked the auditor's letter", "Asha", generate_outputs=False)
    R.approve(case, "Asha", "Draft ready for the committee")
    assert R.verify_audit(case)["ok"]
    assert R.tamper_test(case)["ok"] is False  # scratch copy edited → detected
    assert R.verify_audit(case)["ok"]  # real log untouched
    p = R.run_dir(case) / "audit.jsonl"
    lines = p.read_text().splitlines()
    ev = json.loads(lines[0])
    ev["reason"] = "rewritten history"
    lines[0] = json.dumps(ev)
    p.write_text("\n".join(lines) + "\n")
    r = R.verify_audit(case)
    assert r["ok"] is False and r["broken_at"] == 0


def test_demo_masking():
    on, off = Masker(True), Masker(False)
    assert off.metric_value("headroom_internal_single_ipo", "₹1.00 cr") == "₹1.00 cr"
    assert on.metric_value("headroom_internal_single_ipo", "₹1.00 cr") == MASK
    assert on.metric_value("application_amount", "x") == MASK
    assert on.metric_value("anything", "x", status="PROVISIONAL") == MASK
    assert on.metric_value("market_cap_post", "₹3,809.26 cr") == "₹3,809.26 cr"  # public figure stays
    assert on.rule_text("internal_limit_single_ipo", "Within 12% of X", kind="threshold").count(MASK) == 1
    assert on.rule_text("bank_holding_max", "0.4%", kind="actual") == MASK
    assert on.rule_text("market_cap_min", "₹3,809.26 cr", kind="actual") == "₹3,809.26 cr"
    assert not on.page_allowed("confidential") and not on.page_allowed("restricted") and on.page_allowed("public")
    assert off.page_allowed("confidential")
    assert on.is_internal_field("cme_outstanding")
    assert not on.is_internal_field("pat")
