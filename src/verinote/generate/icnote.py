"""The IC Note (Word). Every fact comes from a verified record and carries an inline citation, e.g. [RHP p. 89].

- Narrative is a deterministic template filled from verified facts (NarrativeOrigin.DETERMINISTIC). An optional
  LLM narrative (stretch) would be labelled AI_GENERATED and pass through the same guardrail.
- Guardrail: every number written in a section's prose must match a value cited in that section; anything else
  is flagged in the section record and in the exception report.
- Recommendation and sign-off sections are always blank for the Investment Committee.
"""

from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt, RGBColor

from ..calculate import display, metric_key
from ..models import (
    CalculatedMetricRecord,
    ComplianceTestRecord,
    ExceptionRecord,
    ExtractedFieldRecord,
    ICNoteSection,
    NarrativeOrigin,
    ValidationStatus,
)
from ..paths import CONFIG_DIR

SHORT = {"RHP": "RHP", "PRICE_BAND_AD": "Price-band ad", "EXCHANGE_FILING": "NSE", "ANCHOR_FILING": "Anchor letter",
         "RATING_RATIONALE": "Rating rationale", "CME_SUMMARY": "CME summary", "APPROVED_INPUTS": "Approved inputs",
         "INVESTMENT_POLICY": "Investment Policy"}
GREY = RGBColor(0x59, 0x59, 0x59)
FLAG = RGBColor(0xC0, 0x00, 0x00)
_NUM = re.compile(r"(?<![\w.])[-−]?₹?\d[\d,]*(?:\.\d+)?%?")


def _fmt_num(v: Decimal, unit: str | None) -> str:
    if unit == "INR_crore":
        return f"₹{v.quantize(Decimal('0.01')):,} cr"
    if unit == "shares":
        return f"{v.quantize(Decimal(1)):,}"
    if unit == "INR":
        return f"₹{v.normalize():,.2f}" if v != v.to_integral_value() else f"₹{int(v):,}"
    if unit == "percent":
        return f"{v}%"
    if unit == "x":
        return f"{v}x"
    return f"{v.normalize():,}" if isinstance(v, Decimal) else str(v)


class Note:
    def __init__(self, fields: list[ExtractedFieldRecord], metrics: list[CalculatedMetricRecord],
                 tests: list[ComplianceTestRecord], summary: dict[str, Any], exceptions: list[ExceptionRecord]):
        self.f = {(r.field_name, r.period): r for r in fields}
        self.m = {metric_key(x.metric, x.period, x.price_basis, x.scenario): x for x in metrics}
        self.tests = tests
        self.t = {x.rule_id: x for x in tests}
        self.summary = summary
        self.exceptions = exceptions
        self.doc = Document()
        st = self.doc.styles["Normal"]
        st.font.name, st.font.size = "Calibri", Pt(10)
        self.sections: list[ICNoteSection] = []
        self._cur: ICNoteSection | None = None
        self._allowed: set[str] = set()

    # ------------------------------------------------------------ fact helpers

    def rec(self, name: str, period: str = "OFFER") -> ExtractedFieldRecord | None:
        r = self.f.get((name, period)) or self.f.get((name, "AS_OF"))
        if r is None or r.value is None or r.validation_status == ValidationStatus.MISSING:
            return None
        return r

    def cite(self, r: ExtractedFieldRecord | None) -> str:
        if r is None or r.citation is None:
            return ""
        doc = SHORT.get(r.citation.doc_id.rsplit("-", 1)[0], r.citation.doc_id.rsplit("-", 1)[0])
        page = r.citation.printed_page or r.citation.pdf_page
        label = f"[{doc} p. {page}]" if page else f"[{doc}]"
        if self._cur is not None:
            self._cur.verified_facts.append(r.record_id or r.field_name)
            if label not in self._cur.sources:
                self._cur.sources.append(label)
        return label

    def val(self, name: str, period: str = "OFFER", cite: bool = True) -> str:
        r = self.rec(name, period)
        if r is None:
            return "[not available in sources]"
        v = r.value
        if isinstance(v, Decimal):
            s = _fmt_num(v, r.unit)
        elif isinstance(v, (int, float)):
            s = _fmt_num(Decimal(str(v)), r.unit)
        elif isinstance(v, dt.date) or (isinstance(v, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", v)):
            d = v if isinstance(v, dt.date) else dt.date.fromisoformat(v)
            s = d.strftime("%d %b %Y")
            self._allow(str(d.day), str(d.year))
        elif isinstance(v, list):
            s = ", ".join(map(str, v))
        else:
            s = str(v)
        self._allow(s)
        return f"{s} {self.cite(r)}" if cite else s

    def met(self, key: str, cite: bool = True) -> str:
        m = self.m.get(key)
        if m is None or m.result is None:
            return f"[{m.exception_status.value if m else 'not computed'}]"
        if self._cur is not None:
            self._cur.calculated_facts.append(key)
        s = m.display or display(m.result, m.unit)
        self._allow(s)
        flag = " (provisional)" if m.exception_status.value == "PROVISIONAL" else ""
        return f"{s}{flag} [calc]" if cite else s

    def _allow(self, *texts: str) -> None:
        for t in texts:
            for n in _NUM.findall(str(t)):
                self._allowed.add(_norm_num(n))

    # ------------------------------------------------------------ document helpers

    def section(self, sid: str, title: str) -> ICNoteSection:
        s = ICNoteSection(section_name=title, section_id=sid)
        self.sections.append(s)
        self._cur = s
        self._allowed = set()
        self.doc.add_heading(title, level=1 if sid != "header" else 0)
        return s

    def para(self, text: str, bold: bool = False, allow: tuple[str, ...] = ()) -> None:
        """Prose with inline [citations] rendered small and grey; numbers checked by the guardrail.

        `allow` names numbers that are legitimately in the text without a field behind them: policy thresholds
        from the public brief, unit definitions, counts of records, and text quoted verbatim from a cited record.
        """
        self._allow(*allow)
        p = self.doc.add_paragraph()
        for part in re.split(r"(\[[^\]]+\])", text):
            if not part:
                continue
            run = p.add_run(part)
            if part.startswith("[") and part.endswith("]"):
                run.font.size, run.font.color.rgb = Pt(8), GREY
            else:
                run.bold = bold
        self._guard(text)
        if self._cur is not None:
            self._cur.narrative += (" " if self._cur.narrative else "") + text
            self._cur.populated = True

    def bullets(self, items: list[str]) -> None:
        for it in items:
            p = self.doc.add_paragraph(style="List Bullet")
            for part in re.split(r"(\[[^\]]+\])", it):
                if part:
                    run = p.add_run(part)
                    if part.startswith("["):
                        run.font.size, run.font.color.rgb = Pt(8), GREY
        if items and self._cur is not None:
            self._cur.populated = True

    def table(self, header: list[str], rows: list[list[Any]]) -> None:
        if not rows:
            return
        t = self.doc.add_table(rows=1, cols=len(header))
        t.style = "Light Grid Accent 1"
        for i, h in enumerate(header):
            t.rows[0].cells[i].text = h
        for r in rows:
            cells = t.add_row().cells
            for i, v in enumerate(r):
                cells[i].text = "" if v is None else str(v)
        for row in t.rows:
            for c in row.cells:
                for p in c.paragraphs:
                    for run in p.runs:
                        run.font.size = Pt(8.5)
        self.doc.add_paragraph()
        if self._cur is not None:
            self._cur.populated = True

    def _guard(self, text: str) -> None:
        prose = re.sub(r"\[[^\]]+\]", " ", text)
        for n in _NUM.findall(prose):
            k = _norm_num(n)
            if len(k.replace(".", "").replace("-", "")) < 2 and "." not in k:
                continue  # single digits (counts, list markers)
            if k not in self._allowed and self._cur is not None:
                self._cur.guardrail_flags.append(f"unsupported number '{n}'")

    # ------------------------------------------------------------ sections

    def build(self, version: int, title_map: dict[str, str]) -> None:
        T = title_map
        issuer = self.val("issuer_name", cite=False)
        fy = sorted({p for (n, p) in self.f if n == "pat" and p.startswith("FY")})
        L = fy[-1] if fy else None
        stubs = sorted({p for (n, p) in self.f if n == "pat" and p.startswith("STUB")})

        self.section("header", T["header"])
        self.para(f"{issuer}: draft v{version} prepared by VeriNote on {dt.date.today():%d %b %Y}. "
                  f"Overall policy status: {self.summary['overall']} (if unblocked: "
                  f"{self.summary['status_if_unblocked']}).", bold=True, allow=(f"{dt.date.today():%d %Y}",))
        self.para("This is a decision-support draft. Every number is cited to its source page; [calc] marks a value "
                  "computed by VeriNote from cited inputs. The recommendation is left to the Investment Committee.")

        self.section("executive_summary", T["executive_summary"])
        self.para(
            f"{issuer} ({self.val('sector')}) is offering {self.val('ofs_shares')} equity shares of face value "
            f"{self.val('face_value')} through an {self.val('issue_type')}; the fresh issue is "
            f"{self.val('fresh_issue_shares')} shares, so the post-issue share count equals the pre-issue count of "
            f"{self.val('post_issue_shares')}. The price band is {self.val('price_band_lower')} to "
            f"{self.val('price_band_upper')}, giving an issue size of {self.met('issue_size|lower_band')} to "
            f"{self.met('issue_size|upper_band')} and a post-issue market capitalisation of "
            f"{self.met('market_cap_post|lower_band')} to {self.met('market_cap_post|upper_band')}.")
        if L:
            self.para(
                f"In {L} the company reported revenue from operations of {self.val('revenue_from_operations', L)}, "
                f"EBITDA of {self.val('ebitda', L)} and restated PAT of {self.val('pat', L)}. At the band the P/E on "
                f"reported diluted EPS is {self.met(metric_key('pe', L, 'lower_band'))} to "
                f"{self.met(metric_key('pe', L, 'upper_band'))}, against an industry average of "
                f"{self.val('industry_pe_average')}. Anchor investors were allotted {self.val('anchor_total_shares')} "
                f"shares at {self.val('anchor_allocation_price')}, i.e. {self.met('anchor_amount')}.")
        self.para(f"Policy tests: {self._counts()}. Overall: {self.summary['overall']}. "
                  + "; ".join(self.summary.get("reasons", [])[:2]) + ".")

        self.section("promoter_background", T["promoter_background"])
        self.para(f"Promoters: {self.val('promoters')}. Promoter and promoter group hold "
                  f"{self.val('promoter_shares_pre')} shares before the offer and {self.val('promoter_shares_post')} "
                  "after it (derived: pre-offer holding less the shares they offer).")

        self.section("company_profile", T["company_profile"])
        r = self.rec("business_description")
        if r:
            self.para(f"In the issuer's words: “{str(r.value)[:900]}” {self.cite(r)}", allow=(str(r.value)[:900],))
        self.para(f"Incorporated on {self.val('incorporation_date')}; CIN {self.val('cin')}; registered office: "
                  f"{self.val('registered_office')}.")

        self.section("industry_overview", T["industry_overview"])
        r = self.rec("industry_outlook")
        if r:
            self.para(f"The RHP's industry chapter covers the following themes {self.cite(r)}:")
            self.bullets([str(x) for x in r.value])

        for sid, field in (("strengths", "competitive_strengths"), ("strategies", "business_strategies")):
            self.section(sid, T[sid])
            r = self.rec(field)
            if r:
                self.para(f"As stated by the issuer {self.cite(r)}:")
                self.bullets([str(x) for x in r.value])

        self.section("issue_details", T["issue_details"])
        rows = [["Issue type", self.val("issue_type")], ["Offer for sale (shares)", self.val("ofs_shares")],
                ["Fresh issue (shares)", self.val("fresh_issue_shares")],
                ["Price band", f"{self.val('price_band_lower', cite=False)} – {self.val('price_band_upper')}"],
                ["Face value", self.val("face_value")], ["Lot size", self.val("lot_size")],
                ["Employee discount", self.val("employee_discount")],
                ["Bid/offer opens", self.val("issue_open_date")], ["Bid/offer closes", self.val("issue_close_date")],
                ["Basis of allotment", self.val("allotment_date")], ["Listing", self.val("listing_date")],
                ["Exchanges", self.val("listing_exchanges")], ["Book running lead managers", self.val("lead_managers")],
                ["Registrar", self.val("registrar")], ["Money blocked (days)", self.met("money_blocked_days")]]
        self.table(["Item", "Detail"], rows)
        cats = [("Anchor", "shares_anchor"), ("QIB (net of anchor)", "shares_qib_net"),
                ("NII ₹2–10 lakh", "shares_nib_2l_to_10l"), ("NII above ₹10 lakh", "shares_nib_above_10l"),
                ("Retail", "shares_retail"), ("Employee reservation", "shares_employee_reservation")]
        self.table(["Category", "Shares", "Share of offer"],
                   [[lbl, self.val(f), self.met(metric_key("category_share_of_issue", scenario=f), cite=False)]
                    for lbl, f in cats])

        self.section("objects", T["objects"])
        r = self.rec("objects_of_issue")
        if r:
            self.para(f"{str(r.value)[:700]} {self.cite(r)} As the issue is entirely an offer for sale, the company "
                      "receives no proceeds.", allow=(str(r.value)[:700],))

        self.section("financial_analysis", T["financial_analysis"])
        periods = fy + stubs
        items = [("Revenue from operations", "revenue_from_operations"), ("Total income", "total_income"),
                 ("EBITDA", "ebitda"), ("PAT", "pat"), ("Diluted EPS (₹)", "eps_diluted"), ("Total equity", "total_equity"),
                 ("Total borrowings", "total_borrowings"), ("Operating cash flow", "operating_cash_flow"),
                 ("RoNW (%)", "ronw"), ("RoCE (%)", "roce")]
        rows = []
        for lbl, f in items:
            rows.append([lbl] + [self.val(f, p, cite=False) for p in periods] + [self.cite(self.rec(f, periods[0]))])
        for lbl, mid in (("EBITDA margin", "ebitda_margin"), ("PAT margin (on total income)", "pat_margin"),
                         ("Debt / equity", "debt_to_equity"), ("Revenue growth", "revenue_growth_yoy")):
            rows.append([lbl] + [self.met(metric_key(mid, p), cite=False) for p in periods] + ["[calc]"])
        self.table(["₹ crore unless stated"] + periods + ["Source"], rows)
        if L and len(fy) >= 2:
            self.para(f"Revenue CAGR {fy[0]}–{L} was {self.met(metric_key('revenue_cagr', f'{fy[0]}-{L}'))} and PAT "
                      f"CAGR {self.met(metric_key('pat_cagr', f'{fy[0]}-{L}'))}. "
                      + (f"The {stubs[-1]} stub period shows PAT of {self.val('pat', stubs[-1])}; stub figures are not "
                         "annualised." if stubs else ""))

        self.section("valuation", T["valuation"])
        rows = []
        for lbl, mid, per in (("Market cap (₹ cr)", "market_cap_post", None), ("P/E (reported diluted EPS)", "pe", L),
                              ("P/E (PAT ÷ post-issue shares)", "pe_on_computed_eps", L), ("P/B", "pb", L),
                              ("EV / EBITDA", "ev_ebitda", L), ("Market cap / sales", "mcap_to_sales", L),
                              ("P/E vs industry average", "pe_premium_to_peer_avg", None)):
            rows.append([lbl] + [self.met(metric_key(mid, per, b), cite=False)
                                 for b in ("lower_band", "upper_band", "anchor_price")])
        self.table(["Metric", "Lower band", "Upper band", "Anchor price"], rows)
        self.para(f"Industry P/E (RHP peer set): high {self.val('industry_pe_high', cite=False)}, low "
                  f"{self.val('industry_pe_low', cite=False)}, average {self.val('industry_pe_average')}. The post-issue "
                  f"market cap would fall below the ₹2,000 crore policy minimum only at a price of "
                  f"{self.met('break_even_price_mcap')}.", allow=("2000",))

        self.section("peer_comparison", T["peer_comparison"])
        r = self.rec("peer_comparison")
        if r:
            self.table(["Company", "Basis", "Revenue (₹ mn)", "P/E", "Diluted EPS", "RoNW %", "NAV"],
                       [[p["company"], p["basis"], p["revenue_inr_million"], p["pe"], p["eps_diluted"],
                         p.get("ronw_pct") or "NA", p["nav"]] for p in r.value])
            self.para(f"Source: Basis for Offer Price {self.cite(r)}.")

        self.section("anchor_assessment", T["anchor_assessment"])
        a = self.rec("anchor_allocations")
        rows = [["Anchor shares", self.val("anchor_total_shares")], ["Anchor amount", self.met("anchor_amount")],
                ["Share of offer", self.met("anchor_share_of_issue")],
                ["Investors (schemes)", str(len(a.value)) + f" {self.cite(a)}" if a else "n/a"],
                ["Mutual fund schemes", self.met("anchor_mf_scheme_count")],
                ["Top-5 share (by scheme / fund house)",
                 (f"{self.met('anchor_top5_share||by_scheme'.replace('||', '|'), cite=False)} / "
                 f"{self.met('anchor_top5_share|by_fund_house', cite=False)}")],
                ["Top-10 share (by scheme / fund house)",
                 (f"{self.met('anchor_top10_share|by_scheme', cite=False)} / "
                 f"{self.met('anchor_top10_share|by_fund_house', cite=False)}")],
                ["HHI / effective investors (fund house)",
                 (f"{self.met('anchor_hhi|by_fund_house', cite=False)} / "
                 f"{self.met('anchor_effective_investors|by_fund_house', cite=False)}")],
                ["Domestic institutional share", self.met("anchor_domestic_institutional_share")],
                ["Anchor price vs lower band", self.met("anchor_premium_to_lower_band")]]
        self.table(["Measure", "Value"], rows)

        self.section("risks", T["risks"])
        r = self.rec("risk_factors")
        if r:
            self.para(f"The first internal risk factors as ordered in the RHP {self.cite(r)}:")
            self.bullets([str(x)[:300] for x in r.value])
        lit = self.rec("outstanding_litigation_summary")
        if lit:
            self.para(f"Outstanding litigation is summarised in the RHP {self.cite(lit)}; see the compliance section for "
                      "the reviewer confirmation.")

        self.section("limits", T["limits"])
        lim_rows = [[t.rule, t.threshold, t.actual_value, t.status.value] for t in self.tests
                    if t.rule_id.startswith("internal_limit")]
        self.table(["Limit", "Threshold", "Position", "Status"], lim_rows)
        if any(t.input_flags for t in self.tests if t.rule_id.startswith("internal_limit")):
            self.para("Bank figures used here are not yet approved inputs; the results are provisional.")

        self.section("regulatory_limits", T["regulatory_limits"])
        self.table(["Limit", "Threshold", "Position", "Status"],
                   [[t.rule, t.threshold, t.actual_value, t.status.value] for t in self.tests
                    if t.rule_id.startswith("regulatory_")])

        self.section("compliance", T["compliance"])
        self.table(["Rule", "Policy clause", "Threshold", "Actual", "Status", "Note"],
                   [[t.rule, t.policy_clause, t.threshold, t.actual_value, t.status.value,
                     (t.reviewer_note or "")[:200]] for t in self.tests if not t.requires_attestation])
        self.para(f"Reviewer confirmations: {self.summary['attestations']['given']} given, "
                  f"{self.summary['attestations']['pending']} pending.")
        self.table(["Condition", "Clause", "Evidence", "Status", "Confirmed by"],
                   [[t.rule, t.policy_clause, (t.actual_value or "")[:160], t.status.value, t.attested_by or ""]
                    for t in self.tests if t.requires_attestation])

        self.section("proposal", T["proposal"])
        self.para(f"Proposed application: {self.met('application_value')} for {self.met('application_shares')} shares "
                  f"at the upper band (lot size {self.val('lot_size', cite=False)}). The 1% holding cap allows "
                  f"{self.met('holding_cap_shares')} shares.")
        tags = list(self.summary.get("by_scenario", {}))
        if tags:
            self.table(["Oversubscription"] + [t.replace("oversub_", "") for t in tags],
                       [["Expected allotment (₹ cr)"] + [self.met(f"expected_allotment_value|{t}", cite=False) for t in tags],
                        ["Bank holding after allotment"] + [self.met(f"post_issue_holding_pct|{t}", cite=False)
                                                            for t in tags],
                        ["Overall status if unblocked"] + [self.summary["by_scenario"][t]["status_if_unblocked"]
                                                           for t in tags]])

        self.section("exceptions", T["exceptions"])
        blocking = [e for e in self.exceptions if e.blocks_conclusion]
        self.para(f"{len(self.exceptions)} exceptions, {len(blocking)} blocking the conclusion. Full list in the "
                  "exception report.", allow=(str(len(self.exceptions)), str(len(blocking))))
        self.bullets([f"{e.category.value}: {e.subject}: {e.message}" for e in blocking[:15]])
        r = self.rec("risk_factors")
        if r and any("164.00%" in str(x) for x in r.value):
            self.para(f"Data-quality flag: a risk factor states top-ten suppliers were 164.00% of total expenses for "
                      f"one period, which is impossible as written {self.cite(r)}. Not used in any calculation.",
                      allow=tuple(str(x) for x in r.value))

        for sid in ("recommendation", "signoff"):
            s = self.section(sid, T[sid])
            s.not_applicable_reason = "Completed by humans only"
            if sid == "recommendation":
                p = self.doc.add_paragraph("To be completed by the Investment Committee. VeriNote does not recommend.")
                p.runs[0].italic = True
                for lbl in ("Recommendation:", "Rationale:", "Conditions:"):
                    self.doc.add_paragraph(f"{lbl} ____________________________________________")
            else:
                for lbl in ("Proposed by:", "Checked by:", "Approved by:"):
                    self.doc.add_paragraph(f"{lbl} ______________________   Date: __________")

        self.section("annexure", T["annexure"])
        d = self.rec("directors")
        if d:
            self.table(["Director", "Designation"], [[x.get("name"), x.get("designation")] for x in d.value])
            self.para(f"Board of directors {self.cite(d)}.")
        s = self.rec("selling_shareholders")
        if s:
            self.table(["Selling shareholder", "Shares offered"],
                       [[x["name"], f"{x['offered_shares']:,}"] for x in s.value])
            self.para(f"Selling shareholders {self.cite(s)}.")

        self.section("sources", T["sources"])
        self.para("Sources: the Red Herring Prospectus, NSE issue pages, price-band advertisements, the anchor "
                  "allocation letter, the credit rating rationale (facts cited, text not reproduced), the Investment "
                  "Policy extract and the bank's exposure summary. Market data comes only from the dated snapshots "
                  "provided. All figures are extracted deterministically and all arithmetic is done in code.")
        self.para("Units: RHP financial tables are in ₹ million and are shown here in ₹ crore (₹1 crore = ₹10 million).",
                  allow=("10",))

    def _counts(self) -> str:
        c = self.summary["counts"]
        return (f"{c['PASS']} pass, {c['FAIL']} fail, {c['CONDITIONAL']} conditional, {c['MANUAL_REVIEW']} manual "
                f"review; {self.summary['attestations']['pending']} reviewer confirmations pending")


def _norm_num(n: str) -> str:
    n = n.replace("₹", "").replace(",", "").replace("−", "-").rstrip("%")
    try:
        d = Decimal(n)
        return format(d.normalize(), "f")
    except (ArithmeticError, ValueError, TypeError, IndexError, AttributeError):
        return n


def load_sections() -> list[dict[str, Any]]:
    with (CONFIG_DIR / "ic_note.yaml").open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)["sections"]


def build_ic_note(case: str, fields, metrics, tests, summary, exceptions, version: int, out: Path) -> dict[str, Any]:
    spec = load_sections()
    note = Note(fields, metrics, tests, summary, exceptions)
    note.build(version, {s["id"]: s["title"] for s in spec})
    note.doc.sections[0].footer.paragraphs[0].text = (
        f"VeriNote draft v{version}. Decision support only; the Investment Committee decides. Confidential.")
    note.doc.sections[0].footer.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER
    out.parent.mkdir(parents=True, exist_ok=True)
    note.doc.save(out)
    for s in note.sections:
        s.narrative_origin = NarrativeOrigin.DETERMINISTIC
    scored = [s for s in note.sections if s.section_id in {x["id"] for x in spec if not x.get("human_only")}]
    populated = sum(1 for s in scored if s.populated)
    flags = [f"{s.section_id}: {f}" for s in note.sections for f in s.guardrail_flags]
    return {"sections": [s.model_dump(mode="json") for s in note.sections], "completeness": {
        "populated": populated, "scored": len(scored), "human_only_blank": len(spec) - len(scored),
        "pct": round(100 * populated / max(1, len(scored)), 1)}, "guardrail_flags": flags}
