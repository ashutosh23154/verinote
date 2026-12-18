"""Task 5: test every applicable Investment Policy rule (config/policy/*.yaml) against fields and metrics.

- Each rule yields a ComplianceTestRecord: rule, exact clause reference, threshold, actual value, status, basis,
  the inputs used and their provenance flags, and evidence citations (RHP pages and the policy clause page).
- A rule needing a bank-internal parameter that is not configured → MANUAL_REVIEW (D19).
- A rule computed from an unapproved input (sample-derived, reviewer estimate) keeps its computed status but is
  flagged; the overall status then stays BLOCKED_MANUAL_REVIEW until the input is approved.
- Qualitative conditions are reviewer attestations; until each is confirmed the overall status is
  BLOCKED_MANUAL_REVIEW (team decision 3). The system never recommends investing or not investing.

Overall: BLOCKED_MANUAL_REVIEW > POLICY_BREACH > CONDITIONAL > ALL_CHECKS_PASS.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from .calculate import _num, metric_key
from .catalogue import load_policy
from .models import (
    CalculatedMetricRecord,
    Citation,
    ComplianceStatus,
    ComplianceTestRecord,
    ExtractedFieldRecord,
    MetricException,
    OverallStatus,
    ValidationStatus,
)

S = ComplianceStatus
_UNAPPROVED = {ValidationStatus.NEEDS_REVIEW, ValidationStatus.CONFLICT}


def clause_ref(pol: dict[str, Any], clause_id: str | None) -> str:
    if not clause_id:
        return "Not found in the policy extract provided"
    c = pol["clauses"].get(clause_id, {})
    parts = [f"Investment Policy {c.get('section', '')}"]
    if c.get("row"):
        parts.append(f"'{c['row']}'")
    if c.get("bullet"):
        parts.append(f"bullet {c['bullet']}")
    parts.append(f"p. {c.get('printed_page')}")
    return ", ".join(parts) + f" [{clause_id}]"


def _pct(x: Decimal | None) -> str:
    return "n/a" if x is None else f"{(x * 100).quantize(Decimal('0.01'))}%"


def _cr(x: Decimal | None) -> str:
    return "n/a" if x is None else f"₹{x.quantize(Decimal('0.01')):,} cr"


class PolicyEngine:
    def __init__(self, fields: list[ExtractedFieldRecord], metrics: list[CalculatedMetricRecord],
                 profile: str = "mainboard", attestations: dict[str, dict[str, Any]] | None = None,
                 clause_text: dict[str, Any] | None = None):
        self.pol = load_policy()
        self.profile = profile
        self.prof = self.pol["profiles"][profile]
        self.fields = {(r.field_name, r.period): r for r in fields}
        self.metrics = {metric_key(m.metric, m.period, m.price_basis, m.scenario): m for m in metrics}
        self.attestations = attestations or {}
        self.clause_text = clause_text or {}
        self.settings = self.pol.get("settings", {})

    # -------------------------------------------------------------- helpers

    def f(self, name: str, period: str = "OFFER") -> ExtractedFieldRecord | None:
        return self.fields.get((name, period))

    def m(self, metric: str, period: str | None = None, basis: str | None = None,
          scenario: str | None = None) -> CalculatedMetricRecord | None:
        return self.metrics.get(metric_key(metric, period, basis, scenario))

    def latest_fy(self) -> str | None:
        fy = sorted({p for (n, p) in self.fields if n == "pat" and p.startswith("FY")})
        return fy[-1] if fy else None

    def _cite(self, *recs: ExtractedFieldRecord | None) -> list[Citation]:
        return [r.citation for r in recs if r is not None and r.citation is not None]

    def _policy_cite(self, clause_id: str | None) -> list[Citation]:
        c = self.pol["clauses"].get(clause_id or "", {})
        if not c:
            return []
        t = self.clause_text.get(clause_id, {})
        return [Citation(doc_id=t.get("doc_id", "INVESTMENT_POLICY"),
                         source_file=t.get("source_file") or "Investment Policy extract",
                         pdf_page=t.get("pdf_page") or self.pol["page_map"].get(c["printed_page"]),
                         printed_page=str(c["printed_page"]), section=c.get("section"),
                         quote=(t.get("text") or "")[:300] or None)]

    def _flags(self, recs: list[Any]) -> list[str]:
        out = []
        for r in recs:
            if isinstance(r, ExtractedFieldRecord):
                if r.validation_status in _UNAPPROVED:
                    tag = (r.note or "").split(";")[0].strip() or r.validation_status.value
                    out.append(f"{r.field_name}: {tag}")
            elif isinstance(r, CalculatedMetricRecord) and r.exception_status == MetricException.PROVISIONAL:
                out.append(f"{r.metric}: PROVISIONAL ({r.inputs.get('_note', '')})")
        return sorted(set(out))

    def record(self, rule: dict[str, Any], status: S, threshold: str, actual: str | None, basis: str,
               inputs: dict[str, Any], used: list[Any], evidence: list[Citation], note: str | None = None
               ) -> ComplianceTestRecord:
        if rule.get("missing_params"):
            status = S.MANUAL_REVIEW
            note = (f"Internal policy parameter(s) not configured: {', '.join(rule['missing_params'])}. "
                    + (note or ""))
        return ComplianceTestRecord(
            rule=rule["rule"], policy_clause=clause_ref(self.pol, rule.get("clause")), threshold=threshold,
            actual_value=actual, status=status, reviewer_note=note, rule_id=rule["rule_id"], basis=basis,
            inputs_used={k: (str(v) if isinstance(v, Decimal) else v) for k, v in inputs.items()},
            input_flags=self._flags(used), evidence=evidence + self._policy_cite(rule.get("clause")))

    # -------------------------------------------------------------- rules

    def run(self) -> list[ComplianceTestRecord]:
        out = []
        for rule in self.prof["rules"]:
            fn = getattr(self, f"rule_{rule['rule_id']}", None)
            if fn is None:
                out.append(self.record(rule, S.MANUAL_REVIEW, "-", None, "No automated test implemented", {}, [], [],
                                       "Reviewer to assess."))
                continue
            app = rule.get("applicable")
            if app is False:
                continue
            out.append(fn(rule))
        out += self.run_attestations()
        return out

    def rule_rating_min(self, rule):
        th = rule["threshold"]
        scale = self.settings["rating_scale"]
        r, o, inst, d = (self.f("credit_rating_long_term", "AS_OF"), self.f("credit_rating_outlook", "AS_OF"),
                         self.f("credit_rating_instrument", "AS_OF"), self.f("credit_rating_date", "AS_OF"))
        threshold = f"≥ {th['min_rating']} with {th['outlook']} outlook"
        if r is None or r.value is None:
            return self.record(rule, S.MANUAL_REVIEW, threshold, None, "No rating in the sources", {}, [], [],
                               "Unrated or rating not found.")
        m = re.search(r"\b(AAA|AA[+-]?|A[+-]?|BBB[+-]?|BB[+-]?|B[+-]?|C|D)\b", str(r.value))
        grade = m.group(1) if m else None
        outlook = str(o.value) if o and o.value else None
        actual = f"{r.value} / {outlook or 'outlook n/a'} ({inst.value if inst else 'instrument n/a'}, {d.value if d else 'date n/a'})"
        inputs = {"rating": r.value, "outlook": outlook, "instrument": inst.value if inst else None}
        if grade is None or outlook is None:
            return self.record(rule, S.MANUAL_REVIEW, threshold, actual, "Rating or outlook unreadable", inputs,
                               [r, o], self._cite(r, o, inst))
        ok_grade = scale.index(grade) <= scale.index(th["min_rating"])
        ok_outlook = outlook.lower() == th["outlook"].lower()
        if not ok_grade or "negative" in outlook.lower():
            status, note = S.FAIL, None
        elif not ok_outlook:
            status, note = S.MANUAL_REVIEW, f"Outlook {outlook} (not Stable): reviewer to assess."
        else:
            status, note = S.PASS, None
        basis = "Issuer long-term rating"
        if status == S.PASS and inst and "bank" in str(inst.value).lower():
            basis = "Rating of the issuer's bank loan facilities, used as the issuer rating (team decision D1)"
            if self.settings.get("rating_bank_facility_treatment") == "MANUAL_REVIEW":
                status, note = S.MANUAL_REVIEW, "Setting: bank-facility ratings need reviewer confirmation."
            else:
                note = "Basis: bank-loan rating, not an issuer rating. Switchable to MANUAL_REVIEW in policy settings."
        return self.record(rule, status, threshold, actual, basis, inputs, [r, o, inst], self._cite(r, o, inst, d), note)

    def rule_mcap_min(self, rule):
        mn = Decimal(str(rule["threshold"]["min_inr_crore"]))
        lo, up = self.m("market_cap_post", None, "lower_band"), self.m("market_cap_post", None, "upper_band")
        be = self.m("break_even_price_mcap")
        lov, upv = (lo.result if lo else None), (up.result if up else None)
        actual = f"{_cr(lov)} at lower band; {_cr(upv)} at upper band"
        inputs = {"mcap_lower": lov, "mcap_upper": upv, "break_even_price": be.result if be else None}
        ev = self._cite(self.f("post_issue_shares"), self.f("price_band_lower"), self.f("price_band_upper"))
        if lov is None or upv is None:
            return self.record(rule, S.MANUAL_REVIEW, f"≥ {_cr(mn)}", actual, "Inputs missing", inputs, [lo, up], ev)
        status = S.PASS if lov >= mn else (S.CONDITIONAL if upv >= mn else S.FAIL)
        note = None if status == S.PASS else f"Break-even price ₹{be.result.quantize(Decimal('0.01'))}" if be and be.result else None
        return self.record(rule, status, f"≥ {_cr(mn)}", actual,
                           "Post-issue shares × price, at both ends of the band", inputs, [lo, up], ev, note)

    def rule_profitability(self, rule):
        need = int(rule["threshold"]["years"]) if rule["threshold"].get("years") else None
        fy = sorted(p for (n, p) in self.fields if n == "pat" and p.startswith("FY"))
        stubs = sorted(p for (n, p) in self.fields if n == "pat" and p.startswith("STUB"))
        if need is None:
            return self.record(rule, S.MANUAL_REVIEW, "-", None, "Years not configured", {}, [], [])
        last = fy[-need:]
        recs = [self.f("pat", p) for p in last]
        vals = {p: _num(r.value) if r else None for p, r in zip(last, recs)}
        threshold = f"Restated consolidated PAT > 0 in each of the last {need} financial years"
        actual = "; ".join(f"{p}: {_cr(v)}" for p, v in vals.items())
        if len(last) < need or any(v is None for v in vals.values()):
            return self.record(rule, S.MANUAL_REVIEW, threshold, actual, "Fewer years available than required",
                               vals, recs, self._cite(*recs))
        profitable = sum(1 for v in vals.values() if v > 0)
        note = None
        if stubs:
            sv = _num(self.f("pat", stubs[-1]).value)
            if sv is not None and sv < 0:
                note = (f"Stub period {stubs[-1]} PAT {_cr(sv)} (loss). The rule tests full financial years; the "
                        "stub loss is shown for the reviewer.")
        if profitable == need:
            status = S.PASS
        else:
            ex = rule["threshold"].get("exemption_years")
            q = self.settings.get("issuer_qualifies_for_profitability_exemption")
            if ex is not None and profitable >= int(ex):
                status = S.PASS if q is True else (S.FAIL if q is False else S.MANUAL_REVIEW)
            else:
                status = S.FAIL
        return self.record(rule, status, threshold, actual, "Restated consolidated statement of profit and loss",
                           vals, recs, self._cite(*recs), note)

    def rule_free_float_min(self, rule):
        mn = Decimal(str(rule["threshold"]["min_pct"])) / 100 if rule["threshold"].get("min_pct") is not None else None
        p, c, x = self.m("free_float_primary"), self.m("free_float_conservative"), self.m("free_float_incl_lockin_exempt")
        pv, cv = (p.result if p else None), (c.result if c else None)
        actual = (f"{_pct(pv)} primary (shares offered ÷ post-issue); {_pct(cv)} conservative (also excluding anchor "
                  f"shares)" + (f"; {_pct(x.result)} if lock-in-exempt AIF shares are counted (information only)"
                                if x and x.result is not None else ""))
        ev = self._cite(self.f("ofs_shares"), self.f("post_issue_shares"), self.f("shares_anchor"),
                        self.f("locked_in_shares_post"))
        inputs = {"primary": pv, "conservative": cv}
        if mn is None or pv is None or cv is None:
            return self.record(rule, S.MANUAL_REVIEW, "-", actual, "Inputs or threshold missing", inputs, [p, c], ev)
        status = S.PASS if (pv >= mn and cv >= mn) else (S.CONDITIONAL if pv >= mn else S.FAIL)
        return self.record(rule, status, f"≥ {_pct(mn)} post-issue, excluding promoter holding and lock-in shares",
                           actual, "DECISIONS D4: every unsold pre-offer share is promoter-held or locked in for six "
                           "months (RHP p.121)", inputs, [p, c], ev)

    def _scenarios(self) -> list[CalculatedMetricRecord]:
        return sorted((m for m in self.metrics.values() if m.metric == "post_issue_holding_pct"),
                      key=lambda m: _num(m.inputs.get("expected_allotment_shares")) or Decimal(0), reverse=True)

    def rule_bank_holding_max(self, rule):
        mx = Decimal(str(rule["threshold"]["max_pct_exclusive"])) / 100
        cap, app, be = self.m("holding_cap_shares"), self.m("application_shares"), self.m("breakeven_oversubscription_holding")
        hold = self.f("existing_holding_shares", "AS_OF")
        post = self.f("post_issue_shares")
        if hold is None or hold.value is None or cap is None or cap.result is None or app is None or app.result is None:
            return self.record(rule, S.MANUAL_REVIEW, f"< {_pct(mx)}", None,
                               "Existing holding or application size unknown", {}, [hold], self._cite(post))
        full = (_num(hold.value) + app.result) / _num(post.value)
        scen = "; ".join(f"{s.scenario}: {_pct(s.result)}" for s in self._scenarios())
        actual = f"{_pct(full)} if the whole bid is allotted" + (f"; {scen}" if scen else "")
        status = S.PASS if full < mx else S.CONDITIONAL
        note = None if status == S.PASS else (
            f"Holding stays below the limit at oversubscription above {be.result.quantize(Decimal('0.01'))}x"
            if be and be.result else None)
        out = self.record(rule, status, f"< {_pct(mx)} of post-issue shares", actual,
                          "(existing holding + allotted shares) ÷ post-issue shares; full allotment is the worst case",
                          {"full_allotment_pct": full}, [hold, app, cap], self._cite(post), note)
        out.scenarios = {s.scenario: {"status": (S.PASS if s.result < mx else S.FAIL).value, "actual": _pct(s.result)}
                         for s in self._scenarios() if s.result is not None}
        return out

    def rule_industry_group_allotment_max(self, rule):
        mx = Decimal(str(rule["threshold"]["max_inr_crore"]))
        ex = self.f("existing_industry_group_allotment", "AS_OF")
        app = self.m("application_value")
        sector = self.f("sector")
        threshold = f"≤ {_cr(mx)} per industry/group"
        if ex is None or ex.value is None:
            return self.record(rule, S.MANUAL_REVIEW, threshold, None,
                               f"Existing {sector.value if sector else 'industry'} exposure not provided in the package",
                               {}, [], self._cite(sector),
                               "Default: MANUAL_REVIEW. A reviewer may enter an estimate (provenance REVIEWER_ESTIMATE).")
        exv = _num(ex.value)
        total = exv + (app.result if app and app.result is not None else Decimal(0))
        status = S.PASS if total <= mx else S.CONDITIONAL
        estimate = "REVIEWER_ESTIMATE" in (ex.note or "")
        note = "Based on a reviewer estimate of existing exposure." if estimate else None
        if status == S.CONDITIONAL:
            be = self.m("breakeven_oversubscription_group_cap")
            note = (note or "") + (f" Within the cap at oversubscription above {be.result.quantize(Decimal('0.01'))}x."
                                   if be and be.result else "")
        return self.record(rule, status, threshold, f"{_cr(total)} if the whole bid is allotted",
                           "Existing industry/group allotment + application", {"total": total}, [ex, app],
                           self._cite(sector), note)

    def rule_stop_loss(self, rule):
        pct = Decimal(str(rule["threshold"]["pct"]))
        trig = {b: self.m("stop_loss_price", None, b) for b in ("lower_band", "upper_band", "anchor_price")}
        actual = "; ".join(f"trigger ₹{t.result.quantize(Decimal('0.01'))} if acquired at {b.replace('_', ' ')}"
                           for b, t in trig.items() if t and t.result is not None)
        return self.record(rule, S.CONDITIONAL, f"Exit review if price falls {pct}% below acquisition price", actual,
                           "Post-purchase monitoring rule: applies after allotment", {}, list(trig.values()),
                           self._cite(self.f("price_band_lower"), self.f("price_band_upper")),
                           "Monitoring condition: set an alert at the trigger price once the acquisition price is known.")

    def _limit_rule(self, rule, metric_id: str, exposure_field: str | None):
        lim = self.m(metric_id, scenario=rule["rule_id"])
        after = self.m("headroom_after_application", scenario=rule["rule_id"])
        app = self.m("application_value")
        th = rule["threshold"]
        threshold = f"≤ {th.get('pct')}% of {th.get('pct_of')}" if th.get("pct") is not None else "not configured"
        exp = self.f(exposure_field, "AS_OF") if exposure_field else None
        base = self.f(th.get("pct_of", ""), "AS_OF")
        used = [lim, after, app, exp, base]
        if lim is None or lim.result is None or after is None or after.result is None:
            return self.record(rule, S.MANUAL_REVIEW, threshold, None, "Limit or exposure inputs missing", {}, used, [])
        expv = _num(exp.value) if exp else Decimal(0)
        status = S.PASS if after.result >= 0 else S.FAIL
        actual = (f"limit {_cr(lim.result)}; existing {_cr(expv)}; application {_cr(app.result if app else None)}; "
                  f"headroom after application {_cr(after.result)}")
        allot = sorted((m for m in self.metrics.values() if m.metric == "headroom_after_allotment"
                        and (m.scenario or "").startswith(rule["rule_id"] + "|")), key=lambda m: m.scenario or "")
        note = ("Headroom after expected allotment: " + "; ".join(
            f"{m.scenario.split('|')[1]}: {_cr(m.result)}" for m in allot)) if allot else None
        basis = ("Tested on the application amount (team decision D2); allotment shown alongside"
                 + ("; exposure is the application alone" if exposure_field is None else ""))
        out = self.record(rule, status, threshold, actual, basis,
                          {"limit": lim.result, "headroom_after_application": after.result}, used, [], note)
        if out.status != S.MANUAL_REVIEW:
            out.scenarios = {m.scenario.split("|")[1]: {"status": (S.PASS if m.result >= 0 else S.FAIL).value,
                                                        "actual": f"headroom {_cr(m.result)}"}
                             for m in allot if m.result is not None}
        return out

    def rule_internal_limit_single_ipo(self, rule):
        return self._limit_rule(rule, "limit_internal_single_ipo", None)

    def rule_internal_limit_total_ipo(self, rule):
        return self._limit_rule(rule, "limit_internal_total_ipo",
                                "existing_ipo_exposure_mainboard" if self.profile == "mainboard" else "existing_ipo_exposure_sme")

    def rule_regulatory_single_entity(self, rule):
        return self._limit_rule(rule, "limit_regulatory_single_entity", "existing_issuer_exposure")

    def rule_regulatory_aggregate_equity(self, rule):
        return self._limit_rule(rule, "limit_regulatory_aggregate_equity", "existing_equity_exposure")

    def rule_regulatory_investee_capital(self, rule):
        mx = Decimal(str(rule["threshold"]["max_pct_exclusive"])) / 100
        hold, app, post = self.f("existing_holding_shares", "AS_OF"), self.m("application_shares"), self.f("post_issue_shares")
        if hold is None or hold.value is None or app is None or app.result is None:
            return self.record(rule, S.MANUAL_REVIEW, f"< {_pct(mx)}", None, "Holding unknown", {}, [hold], [])
        full = (_num(hold.value) + app.result) / _num(post.value)
        return self.record(rule, S.PASS if full < mx else S.FAIL, f"< {_pct(mx)} of investee equity capital",
                           f"{_pct(full)} if the whole bid is allotted", "Same measure as the 1% holding rule (stricter)",
                           {"full_allotment_pct": full}, [hold, app], self._cite(post))

    # -------------------------------------------------------------- attestations

    def run_attestations(self) -> list[ComplianceTestRecord]:
        out = []
        for a in self.prof.get("attestations", []):
            ev_recs = [self.f(n) or self.f(n, "AS_OF") for n in a.get("evidence_fields", [])]
            given = self.attestations.get(a["rule_id"])
            facts = "; ".join(f"{r.field_name}: {str(r.value)[:120]}" for r in ev_recs if r is not None and r.value)
            rec = self.record(a, S.PASS if given else S.MANUAL_REVIEW, "Reviewer confirmation with evidence",
                              facts or None, "Qualitative condition: needs a named reviewer's confirmation",
                              {}, [], self._cite(*ev_recs),
                              (given or {}).get("note") or a.get("note") or "Pending reviewer confirmation.")
            rec.requires_attestation = True
            if given:
                rec.attested_by = given.get("by")
                at = given.get("at")
                rec.attested_at = datetime.fromisoformat(at) if isinstance(at, str) else at
            out.append(rec)
        return out


def overall_status(tests: list[ComplianceTestRecord]) -> dict[str, Any]:
    rules = [t for t in tests if not t.requires_attestation]
    pending = [t.rule_id for t in tests if t.requires_attestation and t.status != S.PASS]
    manual = [t.rule_id for t in rules if t.status == S.MANUAL_REVIEW]
    unapproved = [t.rule_id for t in rules if t.input_flags and t.status != S.MANUAL_REVIEW]
    fails = [t.rule_id for t in rules if t.status == S.FAIL]
    conds = [t.rule_id for t in rules if t.status == S.CONDITIONAL]
    if fails:
        computed = OverallStatus.POLICY_BREACH
    elif conds:
        computed = OverallStatus.CONDITIONAL
    else:
        computed = OverallStatus.ALL_CHECKS_PASS
    overall = OverallStatus.BLOCKED_MANUAL_REVIEW if (manual or pending or unapproved) else computed
    reasons = []
    if manual:
        reasons.append(f"{len(manual)} rule(s) need manual review: {', '.join(manual)}")
    if pending:
        reasons.append(f"{len(pending)} reviewer attestation(s) pending: {', '.join(pending)}")
    if unapproved:
        reasons.append(f"{len(unapproved)} rule(s) rest on unapproved inputs: {', '.join(unapproved)}")
    # What the result looks like at each allotment scenario: rules with scenario results use them, the rest keep
    # their single status. Shown so the committee can see the final picture under realistic oversubscription.
    tags = sorted({k for t in rules for k in t.scenarios}, key=_oversub_order)
    by_scenario = {}
    for tag in tags:
        st = {t.rule_id: S(t.scenarios[tag]["status"]) if tag in t.scenarios else t.status for t in rules}
        worst = (OverallStatus.POLICY_BREACH if S.FAIL in st.values() else OverallStatus.CONDITIONAL
                 if S.CONDITIONAL in st.values() else OverallStatus.ALL_CHECKS_PASS)
        by_scenario[tag] = {
            "status_if_unblocked": worst.value,
            "manual_review": [r for r, v in st.items() if v == S.MANUAL_REVIEW],
            "fail": [r for r, v in st.items() if v == S.FAIL],
            "conditional": [r for r, v in st.items() if v == S.CONDITIONAL],
            "changed": {t.rule_id: f"{t.status.value} → {t.scenarios[tag]['status']} ({t.scenarios[tag]['actual']})"
                        for t in rules if tag in t.scenarios and t.scenarios[tag]["status"] != t.status.value},
        }
    return {"overall": overall.value, "status_if_unblocked": computed.value, "reasons": reasons,
            "by_scenario": by_scenario,
            "counts": {s.value: sum(1 for t in rules if t.status == s) for s in S},
            "attestations": {"pending": len(pending), "given": sum(1 for t in tests if t.requires_attestation) - len(pending)},
            "breaches": fails, "conditional": conds,
            "note": "VeriNote reports policy test results only. The investment decision is the Investment Committee's."}


def _oversub_order(tag: str) -> Decimal:
    m = re.search(r"([\d.]+)x", tag)
    return Decimal(m.group(1)) if m else Decimal(0)


def load_attestations(run_dir: Path) -> dict[str, dict[str, Any]]:
    p = run_dir / "attestations.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def write_policy(run_dir: Path, tests: list[ComplianceTestRecord], summary: dict[str, Any]) -> None:
    with (run_dir / "compliance.jsonl").open("w", encoding="utf-8") as fh:
        for t in tests:
            fh.write(json.dumps(t.model_dump(mode="json"), ensure_ascii=False) + "\n")
    (run_dir / "policy_summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
