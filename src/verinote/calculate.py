"""Task 4: the calculation registry. All arithmetic is Python Decimal on unrounded inputs (CLAUDE.md §6.1).

Every metric in config/metrics.yaml has one implementation here. Each result is a CalculatedMetricRecord with:
- the formula in words, the exact input values used, and lineage (field record ids or other metric keys);
- an exception status: MISSING_INPUT / DIV_ZERO / NEG_DENOM / NON_COMPARABLE, or PROVISIONAL when an input is
  unapproved (sample-derived, reviewer estimate, unverified market data) or in unresolved conflict;
- an Excel formula template over named inputs, used by the IPO Working (M4) and the Python-vs-Excel parity test.

Rounding happens only in `display`, generated last.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal, InvalidOperation, localcontext
from pathlib import Path
from typing import Any

import yaml

from .catalogue import load_policy
from .models import CalculatedMetricRecord, ExtractedFieldRecord, MetricException, ValidationStatus
from .parse.numbers import parse_number
from .paths import CONFIG_DIR

CR = Decimal(10) ** 7  # rupees per crore
MCAP_MIN_CR = Decimal(2000)  # public brief threshold, used by break-even price
GROUP_CAP_CR = Decimal(50)  # public brief threshold
HOLDING_MAX = Decimal("0.01")  # public brief threshold
STOP_LOSS = Decimal("0.05")  # public brief threshold
EPS_TOLERANCE = Decimal("0.05")  # ₹ per share, for the EPS identity check
_PROVISIONAL_STATUSES = {ValidationStatus.NEEDS_REVIEW, ValidationStatus.CONFLICT}


class MetricError(Exception):
    def __init__(self, code: MetricException, why: str = ""):
        super().__init__(why)
        self.code, self.why = code, why


def div(a: Decimal, b: Decimal, *, neg_denom: bool = False) -> Decimal:
    if b == 0:
        raise MetricError(MetricException.DIV_ZERO, "denominator is zero")
    if neg_denom and b < 0:
        raise MetricError(MetricException.NEG_DENOM, "denominator is negative")
    return a / b


def floor_to(x: Decimal, step: Decimal) -> Decimal:
    return (x / step).to_integral_value(rounding=ROUND_FLOOR) * step


def _num(v: Any) -> Decimal | None:
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, Decimal):
        return v
    if isinstance(v, int):
        return Decimal(v)
    if isinstance(v, float):
        return Decimal(str(v))
    if isinstance(v, str):
        return parse_number(v)
    return None


@dataclass
class Ref:
    """An input to a metric: a field (name, period) or another metric key, or a constant."""

    field: str | None = None
    period: str = "OFFER"
    metric: str | None = None
    const: Decimal | None = None
    label: str | None = None


def F(field: str, period: str = "OFFER") -> Ref:
    return Ref(field=field, period=period)


def M(key: str) -> Ref:
    return Ref(metric=key)


def C(value: Any, label: str) -> Ref:
    return Ref(const=Decimal(str(value)), label=label)


def metric_key(metric: str, period: str | None = None, price_basis: str | None = None,
               scenario: str | None = None) -> str:
    return "|".join(x for x in (metric, period, price_basis, scenario) if x)


class Calculator:
    def __init__(self, fields: list[ExtractedFieldRecord], profile: str = "mainboard"):
        self.fields = {(r.field_name, r.period): r for r in fields}
        self.records: list[CalculatedMetricRecord] = []
        self.by_key: dict[str, CalculatedMetricRecord] = {}
        self.profile = profile

    # ------------------------------------------------------------ inputs

    def field(self, name: str, period: str = "OFFER") -> ExtractedFieldRecord | None:
        return self.fields.get((name, period))

    def fval(self, name: str, period: str = "OFFER") -> Decimal | None:
        r = self.field(name, period)
        return _num(r.value) if r else None

    def periods(self, kind: str = "FY") -> list[str]:
        ps = sorted({p for (n, p) in self.fields if n == "revenue_from_operations" and p.startswith(kind)})
        return ps

    def calc(self, metric: str, formula: str, unit: str, refs: dict[str, Ref], fn: Callable[..., Decimal],
             *, period: str | None = None, price_basis: str | None = None, scenario: str | None = None,
             xl: str | None = None, note: str | None = None, check: bool = False) -> CalculatedMetricRecord:
        values: dict[str, Any] = {}
        lineage: dict[str, str] = {}
        status = MetricException.OK
        why = ""
        provisional: list[str] = []
        for name, ref in refs.items():
            if ref.const is not None:
                v: Any = ref.const
                lineage[name] = f"constant: {ref.label}"
            elif ref.metric is not None:
                m = self.by_key.get(ref.metric)
                v = m.result if m else None
                lineage[name] = f"metric:{ref.metric}"
                if m and m.exception_status == MetricException.PROVISIONAL:
                    provisional.append(name)
                elif m and m.exception_status not in (MetricException.OK, MetricException.PROVISIONAL):
                    v = None
            else:
                r = self.field(ref.field, ref.period)
                v = _field_value(r.value) if r else None
                lineage[name] = f"field:{r.record_id}" if r and r.record_id else f"field:{ref.field}[{ref.period}]"
                if r and r.validation_status in _PROVISIONAL_STATUSES:
                    provisional.append(name)
            values[name] = v
        missing = [k for k, v in values.items() if v is None]
        result: Decimal | None = None
        if missing:
            status, why = MetricException.MISSING_INPUT, f"missing: {', '.join(missing)}"
        else:
            try:
                with localcontext() as ctx:
                    ctx.prec = 34
                    result = fn(**values)
            except MetricError as e:
                status, why = e.code, e.why
            except (InvalidOperation, ZeroDivisionError) as e:
                status, why = MetricException.DIV_ZERO, str(e)
            if result is not None and provisional:
                status = MetricException.PROVISIONAL
                why = f"unapproved or conflicting input: {', '.join(provisional)}"
        rec = CalculatedMetricRecord(
            metric=metric, result=result, formula=formula, inputs={k: _jsonable(v) for k, v in values.items()},
            period=period, unit=unit, exception_status=status, price_basis=price_basis, scenario=scenario,
            lineage=lineage, excel_formula=xl)
        rec.display = display(result, unit) if result is not None else status.value
        extra = "; ".join(x for x in (why, note) if x)
        if extra:
            rec.inputs["_note"] = extra
        if check:
            rec.inputs["_check"] = True
        key = metric_key(metric, period, price_basis, scenario)
        self.records.append(rec)
        self.by_key[key] = rec
        return rec

    # ------------------------------------------------------------ registry

    def price_points(self) -> dict[str, Ref]:
        return {"lower_band": F("price_band_lower"), "upper_band": F("price_band_upper"),
                "anchor_price": F("anchor_allocation_price")}

    def run(self) -> list[CalculatedMetricRecord]:
        self._offer()
        self._valuation()
        self._financials()
        self._structure()
        self._anchor_book()
        self._application()
        self._limits()
        return self.records

    def _offer(self) -> None:
        self.calc("post_issue_shares_derived", "pre_issue_shares + fresh_issue_shares", "shares",
                  {"pre_issue_shares": F("pre_issue_shares"), "fresh_issue_shares": F("fresh_issue_shares")},
                  lambda pre_issue_shares, fresh_issue_shares: pre_issue_shares + fresh_issue_shares,
                  xl="=pre_issue_shares+fresh_issue_shares",
                  note="Cross-check: must equal the RHP's post-offer share count.")
        self.calc("total_offer_shares", "fresh_issue_shares + ofs_shares", "shares",
                  {"fresh_issue_shares": F("fresh_issue_shares"), "ofs_shares": F("ofs_shares")},
                  lambda fresh_issue_shares, ofs_shares: fresh_issue_shares + ofs_shares,
                  xl="=fresh_issue_shares+ofs_shares")
        for basis, pref in self.price_points().items():
            px = "price_" + basis
            self.calc("issue_size", "(total_offer_shares × price − shares_employee_reservation × employee_discount) ÷ 1e7",
                      "INR_crore", {"total_offer_shares": M("total_offer_shares"), "price": pref,
                                    "shares_employee_reservation": F("shares_employee_reservation"),
                                    "employee_discount": F("employee_discount")},
                      lambda total_offer_shares, price, shares_employee_reservation, employee_discount:
                      (total_offer_shares * price - shares_employee_reservation * employee_discount) / CR,
                      price_basis=basis,
                      xl=f"=(total_offer_shares*{px}-shares_employee_reservation*employee_discount)/10000000")
            self.calc("fresh_issue_proceeds", "fresh_issue_shares × price ÷ 1e7", "INR_crore",
                      {"fresh_issue_shares": F("fresh_issue_shares"), "price": pref},
                      lambda fresh_issue_shares, price: fresh_issue_shares * price / CR, price_basis=basis,
                      xl=f"=fresh_issue_shares*{px}/10000000")
            self.calc("market_cap_post", "post_issue_shares × price ÷ 1e7", "INR_crore",
                      {"post_issue_shares": F("post_issue_shares"), "price": pref},
                      lambda post_issue_shares, price: post_issue_shares * price / CR, price_basis=basis,
                      xl=f"=post_issue_shares*{px}/10000000")

    def _valuation(self) -> None:
        fy = self.periods()
        if not fy:
            return
        L = fy[-1]
        self.calc("eps_computed", "pat × 1e7 ÷ post_issue_shares", "INR",
                  {"pat": F("pat", L), "post_issue_shares": F("post_issue_shares")},
                  lambda pat, post_issue_shares: div(pat * CR, post_issue_shares), period=L,
                  xl=f"=pat_{L}*10000000/post_issue_shares")
        self.calc("identity_eps", "|eps_computed − eps_diluted| ≤ ₹0.05", "INR",
                  {"eps_computed": M(metric_key("eps_computed", L)), "eps_diluted": F("eps_diluted", L)},
                  lambda eps_computed, eps_diluted: abs(eps_computed - eps_diluted), period=L, check=True,
                  xl=f"=ABS(eps_computed_{L}-eps_diluted_{L})",
                  note="Passes if within ₹0.05: reported diluted EPS uses weighted shares, computed uses post-issue.")
        for basis, pref in self.price_points().items():
            px = "price_" + basis
            mc = M(metric_key("market_cap_post", None, basis))
            self.calc("enterprise_value", "market_cap_post + total_borrowings − cash_and_equivalents − fresh_issue_proceeds",
                      "INR_crore", {"market_cap_post": mc, "total_borrowings": F("total_borrowings", L),
                                    "cash_and_equivalents": F("cash_and_equivalents", L),
                                    "fresh_issue_proceeds": M(metric_key("fresh_issue_proceeds", None, basis))},
                      lambda market_cap_post, total_borrowings, cash_and_equivalents, fresh_issue_proceeds:
                      market_cap_post + total_borrowings - cash_and_equivalents - fresh_issue_proceeds,
                      period=L, price_basis=basis,
                      xl=f"=market_cap_post_{basis}+total_borrowings_{L}-cash_and_equivalents_{L}"
                         f"-fresh_issue_proceeds_{basis}",
                      note="Balance sheet as at the latest full financial year; fresh-issue cash nets off debt.")
            self.calc("pe", "price ÷ eps_diluted", "x", {"price": pref, "eps_diluted": F("eps_diluted", L)},
                      lambda price, eps_diluted: div(price, eps_diluted, neg_denom=True), period=L, price_basis=basis,
                      xl=f"={px}/eps_diluted_{L}", note="Issuer basis: reported diluted EPS, as in the price-band ad.")
            self.calc("pe_on_computed_eps", "price ÷ eps_computed", "x",
                      {"price": pref, "eps_computed": M(metric_key("eps_computed", L))},
                      lambda price, eps_computed: div(price, eps_computed, neg_denom=True), period=L,
                      price_basis=basis, xl=f"={px}/eps_computed_{L}",
                      note="PAT ÷ post-issue shares basis.")
            self.calc("pb", "market_cap_post ÷ (total_equity + fresh_issue_proceeds)", "x",
                      {"market_cap_post": mc, "total_equity": F("total_equity", L),
                       "fresh_issue_proceeds": M(metric_key("fresh_issue_proceeds", None, basis))},
                      lambda market_cap_post, total_equity, fresh_issue_proceeds:
                      div(market_cap_post, total_equity + fresh_issue_proceeds, neg_denom=True),
                      period=L, price_basis=basis,
                      xl=f"=market_cap_post_{basis}/(total_equity_{L}+fresh_issue_proceeds_{basis})",
                      note="Offer-for-sale proceeds go to the sellers, so they never add to net worth.")
            self.calc("ev_ebitda", "enterprise_value ÷ ebitda", "x",
                      {"enterprise_value": M(metric_key("enterprise_value", L, basis)), "ebitda": F("ebitda", L)},
                      lambda enterprise_value, ebitda: div(enterprise_value, ebitda, neg_denom=True),
                      period=L, price_basis=basis, xl=f"=enterprise_value_{L}_{basis}/ebitda_{L}")
            self.calc("mcap_to_sales", "market_cap_post ÷ revenue_from_operations", "x",
                      {"market_cap_post": mc, "revenue_from_operations": F("revenue_from_operations", L)},
                      lambda market_cap_post, revenue_from_operations: div(market_cap_post, revenue_from_operations),
                      period=L, price_basis=basis, xl=f"=market_cap_post_{basis}/revenue_from_operations_{L}")
            self.calc("pe_premium_to_peer_avg", "pe ÷ industry_pe_average − 1", "fraction",
                      {"pe": M(metric_key("pe", L, basis)), "industry_pe_average": F("industry_pe_average", "AS_OF")},
                      lambda pe, industry_pe_average: div(pe, industry_pe_average) - 1, price_basis=basis,
                      xl=f"=pe_{L}_{basis}/industry_pe_average-1")
            self.calc("stop_loss_price", "acquisition price × (1 − 5%)", "INR", {"price": pref},
                      lambda price: price * (1 - STOP_LOSS), price_basis=basis, xl=f"={px}*(1-0.05)")
            self.calc("stop_loss_per_share", "acquisition price × 5%", "INR", {"price": pref},
                      lambda price: price * STOP_LOSS, price_basis=basis, xl=f"={px}*0.05")
        fresh_amt = self.fval("fresh_issue_amount")
        fresh_sh = self.fval("fresh_issue_shares")
        if fresh_amt and fresh_amt > 0 and not fresh_sh:
            self.calc("break_even_price_mcap", "P* = (₹2,000 cr − fresh issue amount) ÷ pre_issue_shares", "INR",
                      {"fresh_issue_amount": F("fresh_issue_amount"), "pre_issue_shares": F("pre_issue_shares")},
                      lambda fresh_issue_amount, pre_issue_shares: div((MCAP_MIN_CR - fresh_issue_amount) * CR,
                                                                       pre_issue_shares),
                      xl="=(2000-fresh_issue_amount)*10000000/pre_issue_shares",
                      note="Fresh issue fixed in amount: post-issue mcap = pre shares × P + F.")
        else:
            self.calc("break_even_price_mcap", "P* = ₹2,000 cr ÷ post_issue_shares", "INR",
                      {"post_issue_shares": F("post_issue_shares")},
                      lambda post_issue_shares: div(MCAP_MIN_CR * CR, post_issue_shares),
                      xl="=2000*10000000/post_issue_shares",
                      note="Fresh issue fixed in shares (zero here: offer for sale only).")
        self.calc("anchor_premium_to_lower_band", "anchor_allocation_price ÷ price_band_lower − 1", "fraction",
                  {"anchor_allocation_price": F("anchor_allocation_price"), "price_band_lower": F("price_band_lower")},
                  lambda anchor_allocation_price, price_band_lower: div(anchor_allocation_price, price_band_lower) - 1,
                  xl="=price_anchor_price/price_lower_band-1")

    def _financials(self) -> None:
        fy = self.periods()
        stubs = self.periods("STUB")
        for p in fy + stubs:
            self.calc("ebitda_margin", "ebitda ÷ revenue_from_operations", "fraction",
                      {"ebitda": F("ebitda", p), "revenue_from_operations": F("revenue_from_operations", p)},
                      lambda ebitda, revenue_from_operations: div(ebitda, revenue_from_operations), period=p,
                      xl=f"=ebitda_{p}/revenue_from_operations_{p}")
            self.calc("pat_margin", "pat ÷ total_income", "fraction",
                      {"pat": F("pat", p), "total_income": F("total_income", p)},
                      lambda pat, total_income: div(pat, total_income), period=p, xl=f"=pat_{p}/total_income_{p}",
                      note="RHP KPI definition: PAT over total income.")
            self.calc("debt_to_equity", "total_borrowings ÷ total_equity", "x",
                      {"total_borrowings": F("total_borrowings", p), "total_equity": F("total_equity", p)},
                      lambda total_borrowings, total_equity: div(total_borrowings, total_equity, neg_denom=True),
                      period=p, xl=f"=total_borrowings_{p}/total_equity_{p}")
            self.calc("cash_conversion", "operating_cash_flow ÷ pat", "x",
                      {"operating_cash_flow": F("operating_cash_flow", p), "pat": F("pat", p)},
                      lambda operating_cash_flow, pat: div(operating_cash_flow, pat, neg_denom=True), period=p,
                      xl=f"=operating_cash_flow_{p}/pat_{p}")
            self.calc("identity_balance_sheet", "total_assets − (total_equity + total_liabilities) = 0", "INR_crore",
                      {"total_assets": F("total_assets", p), "total_equity": F("total_equity", p),
                       "total_liabilities": F("total_liabilities", p)},
                      lambda total_assets, total_equity, total_liabilities: total_assets - total_equity - total_liabilities,
                      period=p, check=True, xl=f"=total_assets_{p}-total_equity_{p}-total_liabilities_{p}")
        ordered = fy + stubs
        for i, p in enumerate(ordered):
            prev = fy[fy.index(p) - 1] if p in fy and fy.index(p) > 0 else (fy[-1] if p in stubs and fy else None)
            if prev is None:
                continue
            self.calc("ronw_computed", "pat ÷ average(total_equity_t, total_equity_(t−1))", "fraction",
                      {"pat": F("pat", p), "total_equity": F("total_equity", p), "total_equity_prev": F("total_equity", prev)},
                      lambda pat, total_equity, total_equity_prev: div(pat, (total_equity + total_equity_prev) / 2,
                                                                       neg_denom=True),
                      period=p, xl=f"=pat_{p}/AVERAGE(total_equity_{p},total_equity_{prev})",
                      note="Not annualised." if p in stubs else "Cross-check against reported RoNW.")
            if p in stubs:
                self.calc("revenue_growth_yoy", "revenue_t ÷ revenue_(t−1) − 1", "fraction", {}, lambda: Decimal(0),
                          period=p)
                rec = self.records[-1]
                rec.result, rec.exception_status, rec.display = None, MetricException.NON_COMPARABLE, "NON_COMPARABLE"
                rec.inputs["_note"] = "Stub period is not comparable with a full financial year."
                continue
            self.calc("revenue_growth_yoy", "revenue_t ÷ revenue_(t−1) − 1", "fraction",
                      {"revenue": F("revenue_from_operations", p), "revenue_prev": F("revenue_from_operations", prev)},
                      lambda revenue, revenue_prev: div(revenue, revenue_prev, neg_denom=True) - 1, period=p,
                      xl=f"=revenue_from_operations_{p}/revenue_from_operations_{prev}-1")
        if len(fy) >= 2:
            first, last, years = fy[0], fy[-1], Decimal(len(fy) - 1)
            for metric, field in (("revenue_cagr", "revenue_from_operations"), ("pat_cagr", "pat")):
                self.calc(metric, f"({field}_last ÷ {field}_first)^(1 ÷ years) − 1", "fraction",
                          {"last": F(field, last), "first": F(field, first), "years": C(years, "years between")},
                          lambda last, first, years: _cagr(last, first, years), period=f"{first}-{last}",
                          xl=f"=({field}_{last}/{field}_{first})^(1/{years})-1")

    def _structure(self) -> None:
        cats = ["shares_anchor", "shares_qib_net", "shares_nib_2l_to_10l", "shares_nib_above_10l", "shares_retail",
                "shares_employee_reservation", "shares_shareholder_reservation"]
        for c in cats:
            self.calc("category_share_of_issue", f"{c} ÷ total_offer_shares", "fraction",
                      {"category_shares": F(c), "total_offer_shares": M("total_offer_shares")},
                      lambda category_shares, total_offer_shares: div(category_shares, total_offer_shares),
                      scenario=c, xl=f"={c}/total_offer_shares")
        refs = {c: F(c) for c in cats}
        refs["total_offer_shares"] = M("total_offer_shares")
        self.calc("identity_category_split", "Σ category shares − total_offer_shares = 0", "shares", refs,
                  lambda total_offer_shares, **kw: sum(kw.values(), Decimal(0)) - total_offer_shares, check=True,
                  xl="=" + "+".join(cats) + "-total_offer_shares")
        self.calc("free_float_primary", "total_offer_shares ÷ post_issue_shares", "fraction",
                  {"total_offer_shares": M("total_offer_shares"), "post_issue_shares": F("post_issue_shares")},
                  lambda total_offer_shares, post_issue_shares: div(total_offer_shares, post_issue_shares),
                  xl="=total_offer_shares/post_issue_shares",
                  note="Policy test basis (D4): every unsold pre-offer share is promoter-held or locked in (RHP p.121).")
        self.calc("free_float_conservative", "(total_offer_shares − shares_anchor) ÷ post_issue_shares", "fraction",
                  {"total_offer_shares": M("total_offer_shares"), "shares_anchor": F("shares_anchor"),
                   "post_issue_shares": F("post_issue_shares")},
                  lambda total_offer_shares, shares_anchor, post_issue_shares:
                  div(total_offer_shares - shares_anchor, post_issue_shares),
                  xl="=(total_offer_shares-shares_anchor)/post_issue_shares",
                  note="Also excludes anchor shares (30/90-day lock-in).")
        self.calc("free_float_incl_lockin_exempt", "(post_issue_shares − locked_in_shares_post) ÷ post_issue_shares",
                  "fraction", {"post_issue_shares": F("post_issue_shares"),
                               "locked_in_shares_post": F("locked_in_shares_post")},
                  lambda post_issue_shares, locked_in_shares_post:
                  div(post_issue_shares - locked_in_shares_post, post_issue_shares),
                  xl="=(post_issue_shares-locked_in_shares_post)/post_issue_shares",
                  note="Information only: counts lock-in-exempt AIF holdings as free (D4).")
        self.calc("money_blocked_days", "allotment_date − issue_close_date", "days",
                  {"allotment_date": F("allotment_date"), "issue_close_date": F("issue_close_date")},
                  lambda allotment_date, issue_close_date: Decimal((_date(allotment_date) - _date(issue_close_date)).days),
                  xl="=allotment_date-issue_close_date")

    def _anchor_book(self) -> None:
        self.calc("anchor_amount", "anchor_total_shares × anchor_allocation_price ÷ 1e7", "INR_crore",
                  {"anchor_total_shares": F("anchor_total_shares"), "anchor_allocation_price": F("anchor_allocation_price")},
                  lambda anchor_total_shares, anchor_allocation_price: anchor_total_shares * anchor_allocation_price / CR,
                  xl="=anchor_total_shares*price_anchor_price/10000000")
        self.calc("anchor_share_of_issue", "anchor_total_shares ÷ total_offer_shares", "fraction",
                  {"anchor_total_shares": F("anchor_total_shares"), "total_offer_shares": M("total_offer_shares")},
                  lambda anchor_total_shares, total_offer_shares: div(anchor_total_shares, total_offer_shares),
                  xl="=anchor_total_shares/total_offer_shares")
        rows_ref = {"rows": F("anchor_allocations")}
        for grouping in ("scheme", "fund_house"):
            rng = "anchor_shares" if grouping == "scheme" else "anchor_house_shares"
            def shares_of(rows, grouping=grouping):
                agg: dict[str, Decimal] = {}
                for r in rows:
                    k = r["investor"] if grouping == "scheme" else (r.get("fund_house") or r["investor"])
                    agg[k] = agg.get(k, Decimal(0)) + Decimal(r["shares"])
                return sorted(agg.values(), reverse=True)

            for n in (5, 10):
                self.calc("anchor_top5_share" if n == 5 else "anchor_top10_share", f"Σ top-{n} {grouping} shares ÷ anchor total", "fraction", rows_ref,
                          lambda rows, n=n, f=shares_of: div(sum(f(rows)[:n], Decimal(0)), sum(f(rows), Decimal(0))),
                          scenario=f"by_{grouping}",
                          xl="=(" + "+".join(f"LARGE({rng},{i})" for i in range(1, n + 1)) + f")/SUM({rng})")
            self.calc("anchor_hhi", f"Σ s_i², s_i = {grouping} shares ÷ anchor total", "fraction", rows_ref,
                      lambda rows, f=shares_of: _hhi(f(rows)), scenario=f"by_{grouping}",
                      xl=f"=SUMPRODUCT(({rng}/SUM({rng}))^2)")
            self.calc("anchor_effective_investors", "1 ÷ anchor_hhi", "count",
                      {"anchor_hhi": M(metric_key("anchor_hhi", scenario=f"by_{grouping}"))},
                      lambda anchor_hhi: div(Decimal(1), anchor_hhi), scenario=f"by_{grouping}",
                      xl=f"=1/anchor_hhi_by_{grouping}")
        self.calc("anchor_domestic_institutional_share", "mutual fund + insurance shares ÷ anchor total", "fraction",
                  rows_ref, lambda rows: div(sum((Decimal(r["shares"]) for r in rows
                                                  if r["category"] in ("mutual_fund", "insurance")), Decimal(0)),
                                             sum((Decimal(r["shares"]) for r in rows), Decimal(0))),
                  note="Category from the issuer's own sub-tables in the anchor letter.",
                  xl='=(SUMIF(anchor_category,"mutual_fund",anchor_shares)+SUMIF(anchor_category,"insurance",'
                     'anchor_shares))/SUM(anchor_shares)')
        self.calc("anchor_mf_scheme_count", "count of distinct mutual-fund schemes", "count", rows_ref,
                  lambda rows: Decimal(len({r["investor"] for r in rows if r["category"] == "mutual_fund"})),
                  xl='=COUNTIF(anchor_category,"mutual_fund")', note="Each anchor row is one scheme.")
        self.calc("identity_anchor_book", "Σ investor shares − anchor_total_shares = 0", "shares",
                  {"rows": F("anchor_allocations"), "anchor_total_shares": F("anchor_total_shares")},
                  lambda rows, anchor_total_shares: sum((Decimal(r["shares"]) for r in rows), Decimal(0))
                  - anchor_total_shares, check=True, xl="=SUM(anchor_shares)-anchor_total_shares")

    def _application(self) -> None:
        upper, lot = F("price_band_upper"), F("lot_size")
        self.calc("application_shares", "min(floor(amount × 1e7 ÷ upper ÷ lot) × lot, floor(max_bid_qty_qib ÷ lot) × lot)",
                  "shares", {"amount": F("proposed_application_amount"), "upper": upper, "lot": lot,
                             "max_bid_qty_qib": F("max_bid_qty_qib")},
                  lambda amount, upper, lot, max_bid_qty_qib: min(floor_to(div(amount * CR, upper), lot),
                                                                  floor_to(max_bid_qty_qib, lot)),
                  xl="=MIN(FLOOR(proposed_application_amount*10000000/price_upper_band,lot_size),"
                     "FLOOR(max_bid_qty_qib,lot_size))")
        self.calc("application_value", "application_shares × price_band_upper ÷ 1e7", "INR_crore",
                  {"application_shares": M("application_shares"), "upper": upper},
                  lambda application_shares, upper: application_shares * upper / CR,
                  xl="=application_shares*price_upper_band/10000000")
        post = F("post_issue_shares")
        self.calc("holding_cap_shares", "ceil(1% × post_issue_shares − existing_holding_shares) − 1", "shares",
                  {"post_issue_shares": post, "existing_holding_shares": F("existing_holding_shares", "AS_OF")},
                  lambda post_issue_shares, existing_holding_shares:
                  (HOLDING_MAX * post_issue_shares - existing_holding_shares).to_integral_value(ROUND_CEILING) - 1,
                  xl="=CEILING(0.01*post_issue_shares-existing_holding_shares,1)-1",
                  note="Largest allotment that keeps the bank's holding strictly below 1%.")
        self.calc("breakeven_oversubscription_holding", "application_shares ÷ holding_cap_shares", "x",
                  {"application_shares": M("application_shares"), "holding_cap_shares": M("holding_cap_shares")},
                  lambda application_shares, holding_cap_shares: div(application_shares, holding_cap_shares,
                                                                     neg_denom=True),
                  xl="=application_shares/holding_cap_shares")
        self.calc("breakeven_oversubscription_group_cap", "application_value ÷ (₹50 cr − existing_industry_group_allotment)",
                  "x", {"application_value": M("application_value"),
                        "existing_group": F("existing_industry_group_allotment", "AS_OF")},
                  lambda application_value, existing_group: div(application_value, GROUP_CAP_CR - existing_group,
                                                                neg_denom=True),
                  xl="=application_value/(50-existing_industry_group_allotment)")
        gmp = self.field("grey_market_premium", "AS_OF")
        self.calc("gmp_premium_pct", "grey_market_premium ÷ price_band_upper", "fraction",
                  {"grey_market_premium": F("grey_market_premium", "AS_OF"), "upper": upper},
                  lambda grey_market_premium, upper: div(grey_market_premium, upper),
                  xl="=grey_market_premium/price_upper_band",
                  note="Unofficial indicator; non-reliance caveat; never used in a policy test." if gmp else None)
        scen = self.field("oversubscription_scenarios", "OFFER")
        for s in (scen.value if scen and isinstance(scen.value, list) else []):
            x = _num(s)
            if x is None or x <= 0:
                continue
            tag = f"oversub_{_plain(x)}x"
            prov = scen.validation_status in _PROVISIONAL_STATUSES
            r = self.calc("expected_allotment_value", "application_value ÷ oversubscription", "INR_crore",
                          {"application_value": M("application_value"), "oversubscription": C(x, tag)},
                          lambda application_value, oversubscription: div(application_value, oversubscription),
                          scenario=tag, xl=f"=application_value/{x}")
            r2 = self.calc("expected_allotment_shares", "floor(application_shares ÷ oversubscription ÷ lot) × lot",
                           "shares", {"application_shares": M("application_shares"), "oversubscription": C(x, tag),
                                      "lot": lot},
                           lambda application_shares, oversubscription, lot:
                           floor_to(div(application_shares, oversubscription), lot),
                           scenario=tag, xl=f"=FLOOR(application_shares/{x},lot_size)")
            r3 = self.calc("post_issue_holding_pct", "(existing_holding_shares + expected_allotment_shares) ÷ post_issue_shares",
                           "fraction", {"existing_holding_shares": F("existing_holding_shares", "AS_OF"),
                                        "expected_allotment_shares": M(metric_key("expected_allotment_shares",
                                                                                  scenario=tag)),
                                        "post_issue_shares": post},
                           lambda existing_holding_shares, expected_allotment_shares, post_issue_shares:
                           div(existing_holding_shares + expected_allotment_shares, post_issue_shares), scenario=tag,
                           xl=f"=(existing_holding_shares+expected_allotment_shares_{tag})/post_issue_shares")
            if prov:
                for rec in (r, r2, r3):
                    if rec.exception_status == MetricException.OK:
                        rec.exception_status = MetricException.PROVISIONAL
                        rec.inputs["_note"] = "scenario list is an unapproved input"

    def _limits(self) -> None:
        prof = load_policy()["profiles"][self.profile]
        rules = {r["rule_id"]: r for r in prof["rules"]}

        def pct_of(rule_id: str) -> tuple[Decimal | None, str | None]:
            th = rules.get(rule_id, {}).get("threshold") or {}
            return _num(th.get("pct")), th.get("pct_of")

        metric_id = {"internal_limit_single_ipo": "limit_internal_single_ipo",
                     "internal_limit_total_ipo": "limit_internal_total_ipo",
                     "regulatory_single_entity": "limit_regulatory_single_entity",
                     "regulatory_aggregate_equity": "limit_regulatory_aggregate_equity"}
        exposure_for = {
            "internal_limit_single_ipo": None,
            "internal_limit_total_ipo": "existing_ipo_exposure_mainboard" if self.profile == "mainboard"
            else "existing_ipo_exposure_sme",
            "regulatory_single_entity": "existing_issuer_exposure",
            "regulatory_aggregate_equity": "existing_equity_exposure",
        }
        for rule_id, exposure in exposure_for.items():
            pct, base = pct_of(rule_id)
            if base is None:
                continue
            refs = {"base": F(base, "AS_OF")}
            if pct is None:
                refs["pct"] = Ref(field="__internal_param_not_configured__")
            else:
                refs["pct"] = C(pct, f"{rule_id} pct (policy)")
            self.calc(metric_id[rule_id], f"pct × {base}", "INR_crore", refs, lambda base, pct: pct / 100 * base,
                      scenario=rule_id, xl=f"={rule_id}_pct/100*{base}")
            exp_ref = F(exposure, "AS_OF") if exposure else C(0, "single-IPO limit tests this application alone")
            lk = metric_key(metric_id[rule_id], scenario=rule_id)
            self.calc("headroom_before", "limit − existing exposure", "INR_crore",
                      {"limit": M(lk), "exposure": exp_ref}, lambda limit, exposure: limit - exposure,
                      scenario=rule_id, xl=f"={_xn(lk)}-{exposure or 0}")
            self.calc("headroom_after_application", "limit − existing exposure − application_value", "INR_crore",
                      {"limit": M(lk), "exposure": exp_ref, "application_value": M("application_value")},
                      lambda limit, exposure, application_value: limit - exposure - application_value,
                      scenario=rule_id, xl=f"={_xn(lk)}-{exposure or 0}-application_value")
            for k, rec in list(self.by_key.items()):
                if rec.metric == "expected_allotment_value" and rec.scenario:
                    self.calc("headroom_after_allotment", "limit − existing exposure − expected_allotment_value",
                              "INR_crore", {"limit": M(lk), "exposure": exp_ref, "allotment": M(k)},
                              lambda limit, exposure, allotment: limit - exposure - allotment,
                              scenario=f"{rule_id}|{rec.scenario}", xl=f"={_xn(lk)}-{exposure or 0}-{_xn(k)}")


# ------------------------------------------------------------ helpers


_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _field_value(v: Any) -> Any:
    """Numbers as Decimal; dates and tables passed through unchanged."""
    if isinstance(v, (list, dict, dt.date)):
        return v
    if isinstance(v, str) and _ISO.match(v):
        return dt.date.fromisoformat(v)
    return _num(v)


def _cagr(last: Decimal, first: Decimal, years: Decimal) -> Decimal:
    if first <= 0:
        raise MetricError(MetricException.NEG_DENOM, "base year is zero or a loss")
    if last <= 0:
        raise MetricError(MetricException.NON_COMPARABLE, "final year is zero or a loss")
    return (last / first) ** (Decimal(1) / years) - 1


def _hhi(shares: list[Decimal]) -> Decimal:
    total = sum(shares, Decimal(0))
    if total == 0:
        raise MetricError(MetricException.DIV_ZERO, "no anchor shares")
    return sum(((s / total) ** 2 for s in shares), Decimal(0))


def _date(v: Any) -> dt.date:
    return v if isinstance(v, dt.date) else dt.date.fromisoformat(str(v)[:10])


def _jsonable(v: Any) -> Any:
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, (dt.date, dt.datetime)):
        return v.isoformat()
    if isinstance(v, list):
        return f"<{len(v)} rows>"
    return v


def display(v: Decimal | None, unit: str | None) -> str:
    if v is None:
        return ""
    if unit == "fraction":
        return f"{(v * 100).quantize(Decimal('0.01'))}%"
    if unit in ("shares", "count", "days"):
        return f"{v.quantize(Decimal(1)):,}" if v == v.to_integral_value() else f"{v.quantize(Decimal('0.01')):,}"
    if unit == "x":
        return f"{v.quantize(Decimal('0.01'))}x"
    if unit == "INR_crore":
        return f"₹{v.quantize(Decimal('0.01')):,} cr"
    if unit == "INR":
        return f"₹{v.quantize(Decimal('0.01')):,}"
    return str(v.quantize(Decimal("0.0001")))


def registry_ids() -> set[str]:
    with (CONFIG_DIR / "metrics.yaml").open(encoding="utf-8") as fh:
        return {m["id"] for m in yaml.safe_load(fh)["metrics"]}


def write_metrics(run_dir: Path, records: list[CalculatedMetricRecord]) -> None:
    with (run_dir / "metrics.jsonl").open("w", encoding="utf-8") as fh:
        for r in records:
            fh.write(json.dumps(r.model_dump(mode="json"), ensure_ascii=False) + "\n")


def load_metrics_jsonl(run_dir: Path) -> list[CalculatedMetricRecord]:
    with (run_dir / "metrics.jsonl").open(encoding="utf-8") as fh:
        return [CalculatedMetricRecord.model_validate_json(x) for x in fh if x.strip()]


def _xn(key: str) -> str:
    """Excel defined name for a metric key."""
    return key.replace("|", "_")


def _plain(x: Decimal) -> str:
    """50 → '50', 2.5 → '2.5' (never scientific notation)."""
    return format(x.normalize(), "f")
