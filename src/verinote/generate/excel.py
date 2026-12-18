"""The IPO Working (Excel). Live formulas over named input cells; extracted / override / effective columns.

Sheets
- Cover: case, version, overall status, legend, disclaimer.
- Inputs: one row per numeric or date value. Effective = override if present, else extracted. Every effective
  cell is a defined name (e.g. post_issue_shares, pat_FY2026), so formulas read like the metric registry.
- Working: every metric as a live Excel formula, next to the Python Decimal result and a parity flag.
  Change an override on Inputs and the whole Working sheet recalculates in Excel.
- Financials, Anchor book, Scenarios, Policy, Sources, Exceptions, Audit.

Values are written unrounded; rounding is only a number format. Internal bank figures live only in the
generated file (outputs/, gitignored).
"""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.workbook.defined_name import DefinedName

from ..calculate import metric_key
from ..models import (
    CalculatedMetricRecord,
    ComplianceTestRecord,
    ExceptionRecord,
    ExtractedFieldRecord,
    ValidationStatus,
)

HEAD = PatternFill("solid", fgColor="1F3864")
HEAD_FONT = Font(bold=True, color="FFFFFF")
INPUT_FILL = PatternFill("solid", fgColor="FFF2CC")  # override column: the only cells a reviewer types into
EFFECTIVE_FILL = PatternFill("solid", fgColor="E2EFDA")
FLAG_FILL = PatternFill("solid", fgColor="FCE4D6")
STATUS_FILL = {"PASS": "C6EFCE", "FAIL": "FFC7CE", "CONDITIONAL": "FFEB9C", "MANUAL_REVIEW": "D9D9D9"}
THIN = Border(bottom=Side(style="thin", color="BFBFBF"))
EXCEL_EPOCH = dt.date(1899, 12, 30)
ALIASES = {"price_lower_band": "price_band_lower", "price_upper_band": "price_band_upper",
           "price_anchor_price": "anchor_allocation_price"}
UNIT_FORMAT = {"INR_crore": '#,##0.00', "INR": '#,##0.00', "shares": '#,##0', "count": '#,##0.00',
               "fraction": '0.00%', "x": '0.00"x"', "days": '0', "percent": '0.00'}
PARITY_TOL = 1e-6


def input_name(field: str, period: str) -> str:
    return field if period in ("OFFER", "AS_OF") else f"{field}_{period}"


def metric_name(m: CalculatedMetricRecord) -> str:
    """Excel defined names allow letters, digits, '_' and '.'; anything else becomes '_'."""
    import re

    return re.sub(r"[^A-Za-z0-9_.]", "_", metric_key(m.metric, m.period, m.price_basis, m.scenario))


def _serial(d: dt.date) -> int:
    return (d - EXCEL_EPOCH).days


def _as_cell(v: Any) -> Any:
    if isinstance(v, Decimal):
        return float(v) if v != v.to_integral_value() or abs(v) > 2**53 else int(v)
    if isinstance(v, dt.date):
        return _serial(v)
    if isinstance(v, str):
        try:
            return _serial(dt.date.fromisoformat(v)) if len(v) == 10 and v[4] == "-" else v
        except ValueError:
            return v
    return v


def _header(ws, cols: list[tuple[str, int]], row: int = 1) -> None:
    for i, (title, width) in enumerate(cols, start=1):
        c = ws.cell(row=row, column=i, value=title)
        c.fill, c.font = HEAD, HEAD_FONT
        c.alignment = Alignment(vertical="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(i)].width = width
    ws.freeze_panes = ws.cell(row=row + 1, column=1)


def _name(wb: Workbook, name: str, sheet: str, ref: str) -> None:
    wb.defined_names[name] = DefinedName(name, attr_text=f"'{sheet}'!{ref}")


def _is_numeric_or_date(r: ExtractedFieldRecord) -> bool:
    v = r.value
    if isinstance(v, bool) or v is None and r.validation_status != ValidationStatus.MISSING:
        return False
    if isinstance(v, (Decimal, int, float, dt.date)):
        return True
    if isinstance(v, str):
        if len(v) == 10 and v[4:5] == "-":
            return True
        try:
            Decimal(v.replace(",", ""))
            return True
        except (ArithmeticError, ValueError, TypeError, IndexError, AttributeError):
            return False
    return v is None


def build_workbook(case: str, fields: list[ExtractedFieldRecord], metrics: list[CalculatedMetricRecord],
                   tests: list[ComplianceTestRecord], summary: dict[str, Any], exceptions: list[ExceptionRecord],
                   audit: list[dict[str, Any]], policy_params: dict[str, Any], version: int, out: Path,
                   overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    """Write the workbook. Returns {metric_name: (cell_ref, python_value)} for the parity test."""
    overrides = overrides or {}
    wb = Workbook()
    cover = wb.active
    cover.title = "Cover"

    # ------------------------------------------------------------------ Inputs
    ws = wb.create_sheet("Inputs")
    _header(ws, [("Name (formula reference)", 34), ("Field", 30), ("Period", 14), ("Unit", 11),
                 ("Extracted", 16), ("Override", 14), ("Effective", 16), ("Status", 15), ("Source", 34),
                 ("Verbatim quote", 60), ("Record id", 9)])
    row = 2
    input_rows: dict[str, int] = {}
    for r in sorted(fields, key=lambda r: (r.field_name, r.period or "")):
        if not _is_numeric_or_date(r) or isinstance(r.value, list):
            continue
        name = input_name(r.field_name, r.period or "OFFER")
        if name in input_rows:
            continue
        val = _as_cell(r.value)
        is_date = isinstance(r.value, dt.date) or (isinstance(r.value, str) and len(r.value) == 10 and r.value[4] == "-")
        if isinstance(val, str):
            try:
                val = float(Decimal(val.replace(",", "")))
            except (ArithmeticError, ValueError, TypeError, IndexError, AttributeError):
                continue
        ws.cell(row=row, column=1, value=name)
        ws.cell(row=row, column=2, value=r.field_name)
        ws.cell(row=row, column=3, value=r.period)
        ws.cell(row=row, column=4, value=r.unit)
        e = ws.cell(row=row, column=5, value=val)
        o = ws.cell(row=row, column=6, value=_as_cell(overrides.get(name)) if name in overrides else None)
        o.fill = INPUT_FILL
        f = ws.cell(row=row, column=7, value=f"=IF(ISBLANK(F{row}),E{row},F{row})")
        f.fill = EFFECTIVE_FILL
        fmt = "dd-mmm-yyyy" if is_date else UNIT_FORMAT.get(r.unit or "", "General")
        for c in (e, o, f):
            c.number_format = fmt
        st = ws.cell(row=row, column=8, value=r.validation_status.value)
        if r.validation_status != ValidationStatus.VERIFIED and r.validation_status != ValidationStatus.CORROBORATED:
            st.fill = FLAG_FILL
        ws.cell(row=row, column=9, value=r.citation.label() if r.citation else (r.page_or_section or ""))
        ws.cell(row=row, column=10, value=(r.citation.quote or "")[:300] if r.citation else (r.note or ""))
        ws.cell(row=row, column=11, value=r.record_id)
        _name(wb, name, "Inputs", f"$G${row}")
        input_rows[name] = row
        row += 1
    for alias, target in ALIASES.items():
        if target in input_rows:
            _name(wb, alias, "Inputs", f"$G${input_rows[target]}")
    # policy parameters used by limit formulas
    row += 1
    ws.cell(row=row, column=1, value="Policy parameters (from the policy configuration)").font = Font(bold=True)
    row += 1
    for pname, pval in policy_params.items():
        ws.cell(row=row, column=1, value=pname)
        ws.cell(row=row, column=2, value="policy threshold (%)")
        e = ws.cell(row=row, column=5, value=_as_cell(pval) if pval is not None else None)
        ws.cell(row=row, column=6).fill = INPUT_FILL
        ws.cell(row=row, column=7, value=f"=IF(ISBLANK(F{row}),E{row},F{row})").fill = EFFECTIVE_FILL
        ws.cell(row=row, column=8, value="CONFIGURED" if pval is not None else "NOT CONFIGURED")
        _name(wb, pname, "Inputs", f"$G${row}")
        del e
        row += 1

    # ------------------------------------------------------------------ Anchor book (ranges for anchor formulas)
    wa = wb.create_sheet("Anchor book")
    _header(wa, [("Investor / scheme", 46), ("Fund house", 30), ("Category", 14), ("Shares", 12), ("Price", 9),
                 ("Amount (₹)", 16), ("% of anchor", 11), ("Source page", 10), ("", 4), ("Fund house", 30),
                 ("Shares", 12)])
    anchor = next((f for f in fields if f.field_name == "anchor_allocations" and isinstance(f.value, list)), None)
    rows = anchor.value if anchor else []
    for i, a in enumerate(rows, start=2):
        wa.cell(row=i, column=1, value=a.get("investor"))
        wa.cell(row=i, column=2, value=a.get("fund_house") or a.get("investor"))
        wa.cell(row=i, column=3, value=a.get("category"))
        wa.cell(row=i, column=4, value=_as_cell(Decimal(str(a["shares"])))).number_format = "#,##0"
        wa.cell(row=i, column=5, value=_as_cell(Decimal(str(a.get("price") or 0))))
        wa.cell(row=i, column=6, value=f"=D{i}*E{i}").number_format = "#,##0"
        wa.cell(row=i, column=7, value=f"=D{i}/SUM($D$2:$D${len(rows) + 1})").number_format = "0.00%"
        wa.cell(row=i, column=8, value=a.get("pdf_page"))
    n = len(rows) + 1
    houses = list(dict.fromkeys((a.get("fund_house") or a.get("investor")) for a in rows))
    for j, h in enumerate(houses, start=2):
        wa.cell(row=j, column=10, value=h)
        wa.cell(row=j, column=11, value=f"=SUMIF($B$2:$B${n},J{j},$D$2:$D${n})").number_format = "#,##0"
    if rows:
        _name(wb, "anchor_shares", "Anchor book", f"$D$2:$D${n}")
        _name(wb, "anchor_category", "Anchor book", f"$C$2:$C${n}")
        _name(wb, "anchor_house_shares", "Anchor book", f"$K$2:$K${len(houses) + 1}")

    # ------------------------------------------------------------------ Working (metrics)
    wm = wb.create_sheet("Working", 1)
    _header(wm, [("Metric", 30), ("Price basis / scenario", 26), ("Period", 14), ("Formula", 52),
                 ("Excel (live)", 16), ("Python (Decimal)", 18), ("Match", 8), ("Unit", 10), ("Status", 15),
                 ("Note", 50), ("Defined name", 40)])
    parity: dict[str, Any] = {}
    defined = set(input_rows) | set(ALIASES) | set(policy_params) | {"anchor_shares", "anchor_category",
                                                                      "anchor_house_shares"}
    # first pass: register names so formulas may reference metrics in any order
    order = list(metrics)
    for i, m in enumerate(order, start=2):
        defined.add(metric_name(m))
    for i, m in enumerate(order, start=2):
        name = metric_name(m)
        wm.cell(row=i, column=1, value=m.metric)
        wm.cell(row=i, column=2, value=m.price_basis or m.scenario)
        wm.cell(row=i, column=3, value=m.period)
        wm.cell(row=i, column=4, value=m.formula)
        fmt = UNIT_FORMAT.get(m.unit or "", "General")
        xl = m.excel_formula
        live = wm.cell(row=i, column=5)
        refs_ok = xl is not None and m.result is not None and _refs_defined(xl, defined)
        if refs_ok:
            live.value = xl
        else:
            live.value = None if m.result is None else "n/a"
        live.number_format = fmt
        py = wm.cell(row=i, column=6, value=_as_cell(m.result) if m.result is not None else m.exception_status.value)
        py.number_format = fmt
        if refs_ok:
            wm.cell(row=i, column=7, value=f'=IF(ABS(E{i}-F{i})<={PARITY_TOL}*MAX(1,ABS(F{i})),"✓","✗")')
            parity[name] = {"cell": f"E{i}", "python": m.result}
        wm.cell(row=i, column=8, value=m.unit)
        stc = wm.cell(row=i, column=9, value=m.exception_status.value)
        if m.exception_status.value != "OK":
            stc.fill = FLAG_FILL
        wm.cell(row=i, column=10, value=m.inputs.get("_note"))
        wm.cell(row=i, column=11, value=name)
        _name(wb, name, "Working", f"$E${i}")

    # ------------------------------------------------------------------ Financials
    wf = wb.create_sheet("Financials", 2)
    periods = sorted({r.period for r in fields if r.field_name == "revenue_from_operations" and r.period},
                     key=lambda p: (p.startswith("STUB"), p))
    items = ["revenue_from_operations", "other_income", "total_income", "ebitda", "depreciation_amortisation",
             "finance_costs", "profit_before_tax", "pat", "eps_basic", "eps_diluted", "equity_share_capital",
             "total_equity", "total_borrowings", "total_assets", "total_liabilities", "cash_and_equivalents",
             "operating_cash_flow", "ronw", "roce", "nav_per_share"]
    _header(wf, [("₹ crore unless stated (restated consolidated)", 36)] + [(p, 15) for p in periods])
    r = 2
    for it in items:
        if not any(input_name(it, p) in input_rows for p in periods):
            continue
        wf.cell(row=r, column=1, value=it)
        for j, p in enumerate(periods, start=2):
            nm = input_name(it, p)
            if nm in input_rows:
                c = wf.cell(row=r, column=j, value=f"={nm}")
                c.number_format = "#,##0.00"
        r += 1
    r += 1
    for mid in ("ebitda_margin", "pat_margin", "debt_to_equity", "ronw_computed", "revenue_growth_yoy",
                "cash_conversion"):
        wf.cell(row=r, column=1, value=mid).font = Font(italic=True)
        for j, p in enumerate(periods, start=2):
            nm = metric_key(mid, p).replace("|", "_")
            mrec = next((m for m in metrics if metric_name(m) == nm), None)
            if mrec is not None and parity.get(nm):
                c = wf.cell(row=r, column=j, value=f"={nm}")
                c.number_format = UNIT_FORMAT.get(mrec.unit or "", "General")
            elif mrec is not None:
                wf.cell(row=r, column=j, value=mrec.exception_status.value)
        r += 1

    # ------------------------------------------------------------------ Scenarios
    wsn = wb.create_sheet("Scenarios", 3)
    tags = sorted({m.scenario for m in metrics if m.metric == "expected_allotment_value" and m.scenario},
                  key=lambda t: float(t.split("_")[1].rstrip("x")))
    _header(wsn, [("Allotment scenario", 34)] + [(t.replace("oversub_", "") + " oversubscribed", 18) for t in tags])
    lines = [("Expected allotment (₹ cr)", "expected_allotment_value"), ("Expected allotment (shares)",
                                                                       "expected_allotment_shares"),
             ("Bank holding after allotment", "post_issue_holding_pct")]
    for k, (label, mid) in enumerate(lines, start=2):
        wsn.cell(row=k, column=1, value=label)
        for j, t in enumerate(tags, start=2):
            nm = f"{mid}_{t}"
            if nm in parity:
                c = wsn.cell(row=k, column=j, value=f"={nm}")
                c.number_format = UNIT_FORMAT.get(next(m.unit for m in metrics if metric_name(m) == nm) or "", "General")
    k = len(lines) + 3
    wsn.cell(row=k, column=1, value="Overall status if unblocked").font = Font(bold=True)
    for j, t in enumerate(tags, start=2):
        sc = summary.get("by_scenario", {}).get(t, {})
        c = wsn.cell(row=k, column=j, value=sc.get("status_if_unblocked"))
        c.fill = PatternFill("solid", fgColor="FFEB9C" if sc.get("status_if_unblocked") == "CONDITIONAL" else
                             "C6EFCE" if sc.get("status_if_unblocked") == "ALL_CHECKS_PASS" else "FFC7CE")
    for t_rule in tests:
        if t_rule.scenarios:
            k += 1
            wsn.cell(row=k, column=1, value=t_rule.rule_id)
            for j, t in enumerate(tags, start=2):
                sc = t_rule.scenarios.get(t)
                if sc:
                    c = wsn.cell(row=k, column=j, value=f"{sc['status']} ({sc['actual']})")
                    c.fill = PatternFill("solid", fgColor=STATUS_FILL.get(sc["status"], "FFFFFF"))
    wsn.cell(row=k + 2, column=1, value="Scenario list is an input on the Inputs sheet; values recompute live.")

    # ------------------------------------------------------------------ Policy
    wp = wb.create_sheet("Policy", 4)
    _header(wp, [("Rule", 46), ("Policy clause", 52), ("Threshold", 30), ("Actual", 60), ("Status", 15),
                 ("Basis", 46), ("Reviewer note", 50), ("Input flags", 40), ("Attested by", 16), ("Evidence", 40)])
    for i, t in enumerate(tests, start=2):
        vals = [t.rule, t.policy_clause, t.threshold, t.actual_value, t.status.value, t.basis, t.reviewer_note,
                "; ".join(t.input_flags), t.attested_by, "; ".join(c.label() for c in t.evidence)]
        for j, v in enumerate(vals, start=1):
            c = wp.cell(row=i, column=j, value=v)
            c.alignment = Alignment(wrap_text=True, vertical="top")
        wp.cell(row=i, column=5).fill = PatternFill("solid", fgColor=STATUS_FILL.get(t.status.value, "FFFFFF"))
    i = len(tests) + 3
    wp.cell(row=i, column=1, value="Overall status").font = Font(bold=True)
    wp.cell(row=i, column=2, value=summary["overall"]).font = Font(bold=True)
    wp.cell(row=i + 1, column=1, value="Status if unblocked")
    wp.cell(row=i + 1, column=2, value=summary["status_if_unblocked"])
    for k2, reason in enumerate(summary.get("reasons", []), start=i + 2):
        wp.cell(row=k2, column=2, value=reason)

    # ------------------------------------------------------------------ Sources (every field, incl. text)
    wso = wb.create_sheet("Sources")
    _header(wso, [("Field", 30), ("Period", 14), ("Value", 50), ("Unit", 11), ("Status", 14), ("Source file", 34),
                  ("Page", 10), ("Verbatim quote", 70), ("Confidence", 10), ("Method", 12), ("Corroborated by", 34),
                  ("Note", 50)])
    for i, f in enumerate(sorted(fields, key=lambda x: (x.field_name, x.period or "")), start=2):
        val = f.value
        if isinstance(val, list):
            val = f"<table: {len(val)} rows>" if val and isinstance(val[0], dict) else "; ".join(map(str, val))
        cit = f.citation
        vals = [f.field_name, f.period, str(val) if val is not None else None, f.unit, f.validation_status.value,
                cit.source_file if cit else f.source_file, (cit.printed_page or cit.pdf_page) if cit else None,
                (cit.quote or "")[:400] if cit else None, float(f.confidence), f.method.value if f.method else None,
                "; ".join(c.label() for c in f.corroborations), f.note]
        for j, v in enumerate(vals, start=1):
            wso.cell(row=i, column=j, value=v)
        if f.validation_status not in (ValidationStatus.VERIFIED, ValidationStatus.CORROBORATED):
            wso.cell(row=i, column=5).fill = FLAG_FILL

    # ------------------------------------------------------------------ Exceptions
    wx = wb.create_sheet("Exceptions")
    _header(wx, [("Id", 7), ("Category", 20), ("Severity", 13), ("Subject", 34), ("Message", 70),
                 ("Blocks conclusion", 10), ("Candidates", 80), ("Resolution", 30)])
    for i, e in enumerate(exceptions, start=2):
        cands = "; ".join(f"{c.get('value')} [{c.get('source')}]" for c in e.candidates)[:500]
        vals = [e.exception_id, e.category.value, e.severity.value, e.subject, e.message,
                "yes" if e.blocks_conclusion else "no", cands, json.dumps(e.resolution, default=str) if e.resolution else None]
        for j, v in enumerate(vals, start=1):
            wx.cell(row=i, column=j, value=v)

    # ------------------------------------------------------------------ Audit
    wau = wb.create_sheet("Audit")
    _header(wau, [("Version", 8), ("Timestamp (UTC)", 22), ("Actor", 16), ("Action", 16), ("Target", 30),
                  ("Before", 30), ("After", 30), ("Reason", 50), ("Hash", 20)])
    for i, a in enumerate(audit, start=2):
        vals = [a.get("version"), a.get("timestamp"), a.get("actor"), a.get("action"), a.get("target"),
                _short(a.get("before_value")), _short(a.get("after_value")), a.get("reason"), (a.get("hash") or "")[:16]]
        for j, v in enumerate(vals, start=1):
            wau.cell(row=i, column=j, value=v)

    # ------------------------------------------------------------------ Cover
    cover.column_dimensions["A"].width = 30
    cover.column_dimensions["B"].width = 90
    issuer = next((f.value for f in fields if f.field_name == "issuer_name"), case)
    lines_c = [
        ("IPO Working", None), ("Issuer", issuer), ("Case", case), ("Version", version),
        ("Generated (UTC)", dt.datetime.now(dt.UTC).strftime("%Y-%m-%d %H:%M")),
        ("Overall policy status", summary["overall"]), ("Status if unblocked", summary["status_if_unblocked"]),
        ("", None),
        ("How to read this workbook", ("Inputs holds every extracted value with its source page and quote. Type a "
         "corrected value in the yellow Override column and every formula on Working, Financials and Scenarios "
         "recalculates from the green Effective column. Working shows each metric as a live Excel formula next to "
         "the Python result; Match ✓ means they agree to 1e-6.")),
        ("Statuses", ("PASS / FAIL / CONDITIONAL / MANUAL_REVIEW per rule; overall BLOCKED_MANUAL_REVIEW > "
         "POLICY_BREACH > CONDITIONAL > ALL_CHECKS_PASS.")),
        ("Decision", ("VeriNote prepares the working and tests the policy. It does not recommend investing or not "
         "investing: the Investment Committee decides.")),
        ("Confidential", "Contains bank-internal figures. Do not distribute outside the approval workflow."),
    ]
    for i, (k3, v) in enumerate(lines_c, start=1):
        a = cover.cell(row=i, column=1, value=k3)
        a.font = Font(bold=True, size=14 if i == 1 else 11)
        if v is not None:
            b = cover.cell(row=i, column=2, value=v)
            b.alignment = Alignment(wrap_text=True, vertical="top")
    cover["B6"].comment = Comment("See the Policy sheet for the reasons.", "VeriNote")

    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)
    return parity


def _short(v: Any) -> Any:
    if v is None:
        return None
    s = json.dumps(v, default=str, ensure_ascii=False) if not isinstance(v, str) else v
    return s[:120]


def _refs_defined(formula: str, defined: set[str]) -> bool:
    import re

    tokens = set(re.findall(r"[A-Za-z_][A-Za-z0-9_.]*", formula.lstrip("=")))
    funcs = {"MIN", "MAX", "FLOOR", "CEILING", "ABS", "AVERAGE", "SUM", "SUMPRODUCT", "SUMIF", "COUNTIF", "LARGE",
             "IF", "ISBLANK", "E"}
    unknown = [t for t in tokens if t.upper() not in funcs and t not in defined and not re.fullmatch(r"\d+E\d*", t)
               and not t.startswith('"')]
    # string literals inside SUMIF/COUNTIF
    unknown = [t for t in unknown if f'"{t}"' not in formula]
    return not unknown
