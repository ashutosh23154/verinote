"""Evaluation against the local answer key (data/local/answer_key/, never committed).

Field accuracy compares each reconciled value with the key's verified value, in the key's unit, within the
display tolerance of D31. Rows the key marks NOT_IN_SOURCE / MISSING_IN_SOURCES are scored on abstention:
correct only if VeriNote reports the field as missing (or, for internal figures, as an unapproved input), never
an invented value. Internal bank figures are scored separately: they are approved inputs, not extractions.
Results are labelled "against an AI-verified, human-spot-checked key" (D30).
"""

from __future__ import annotations

import datetime as dt
import json
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from .catalogue import load_fields
from .models import ExtractedFieldRecord, ValidationStatus
from .paths import LOCAL_DIR

KEY_PATH = LOCAL_DIR / "answer_key" / "tonbo_answer_key.xlsx"
LABEL = "against an AI-verified, human-spot-checked key"
TOL = Decimal("0.0105")
QUALITATIVE = {"sector", "business_description", "competitive_strengths", "business_strategies", "industry_outlook",
               "risk_factors", "objects_of_issue", "registered_office", "issue_type", "wilful_defaulter_statement",
               "outstanding_litigation_summary", "contingent_liabilities", "anchor_allocations", "peer_comparison",
               "selling_shareholders", "directors", "market_maker"}


def _num(x: Any) -> Decimal | None:
    if x is None or isinstance(x, bool):
        return None
    if isinstance(x, (int, float, Decimal)):
        return Decimal(str(x))
    s = str(x).strip().replace(",", "").replace("%", "")
    neg = s.startswith("(") and s.endswith(")")
    s = s.strip("()")
    try:
        v = Decimal(s)
    except InvalidOperation:
        return None
    return -v if neg else v


def _norm(s: Any) -> str:
    s = re.sub(r"\([^)]*\)", " ", str(s).lower())
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def _key_in_our_unit(val: Any, key_unit: str | None, our_unit: str | None) -> Decimal | None:
    v = _num(val)
    if v is None:
        return None
    if key_unit == "in ₹ million" and our_unit == "INR_crore":
        return v / 10
    return v


def compare(key_row: dict[str, Any], rec: ExtractedFieldRecord | None) -> tuple[bool, str]:
    kv, ku = key_row["verified_value"], key_row["verified_unit"]
    if rec is None or rec.value is None:
        return False, "missing in VeriNote"
    ours = rec.value
    if isinstance(ours, (Decimal, int)) and not isinstance(ours, bool):
        k = _key_in_our_unit(kv, ku, rec.unit)
        if k is None:
            return False, f"key value not numeric: {kv!r}"
        diff = abs(Decimal(ours) - k)
        return diff <= TOL, f"ours {ours} vs key {k} (diff {diff})"
    if isinstance(ours, (dt.date, dt.datetime)):
        kd = kv.date().isoformat() if isinstance(kv, dt.datetime) else str(kv)[:10]
        return ours.isoformat()[:10] == kd, f"ours {ours} vs key {kd}"
    ours_text = _norm(json.dumps(ours, default=str, ensure_ascii=False) if isinstance(ours, (list, dict)) else ours)
    items = [i for i in re.split(r";", str(kv)) if i.strip()] if ";" in str(kv) else [str(kv)]
    nums_key = set(re.findall(r"\d[\d,]{3,}", str(kv)))
    nums_ok = all(n.replace(",", "") in ours_text.replace(" ", "") or n.replace(",", "") in
                  json.dumps(ours, default=str, ensure_ascii=False).replace(",", "") for n in nums_key)
    item_ok = all(" ".join(_norm(i).split()[:3]) in ours_text for i in items if _norm(i))
    return item_ok and nums_ok, f"text items {'ok' if item_ok else 'differ'}; numbers {'ok' if nums_ok else 'differ'}"


def compare_qualitative(key_row: dict[str, Any], rec: ExtractedFieldRecord | None) -> tuple[bool, str]:
    """Narrative fields: found at the key's page (±1) and containing every multi-digit number the key cites."""
    if rec is None or rec.value in (None, "", []):
        return False, "missing in VeriNote"
    cit = rec.citation
    kp = key_row.get("printed_page") or key_row.get("pdf_page")
    ours_p = (cit.printed_page or cit.pdf_page) if cit else None
    rng = re.search(r"pp\. (\d+)-(\d+)", rec.note or "")
    try:
        if rng and kp is not None:
            page_ok = int(rng.group(1)) - 1 <= int(str(key_row.get("pdf_page") or kp)) <= int(rng.group(2)) + 1
        else:
            page_ok = kp is None or (ours_p is not None and abs(int(str(ours_p)) - int(str(kp))) <= 1)
    except ValueError:
        page_ok = False
    blob = (json.dumps(rec.value, default=str, ensure_ascii=False) + " " + (rec.note or "")).replace(",", "")
    # quantities only (comma-grouped or 5+ digits); years and section numbers are not facts to match
    nums = [n.replace(",", "") for n in re.findall(r"\d{1,3}(?:,\d{2,3})+|\d{5,}", str(key_row["verified_value"]))]
    missing = [n for n in nums if n not in blob]
    return page_ok and not missing, (f"page ours {ours_p} vs key {kp}" + (f"; numbers missing {missing[:4]}"
                                                                        if missing else ""))


def load_key(path: Path = KEY_PATH) -> list[dict[str, Any]]:
    import openpyxl

    ws = openpyxl.load_workbook(path, read_only=True)["fields"]
    rows = list(ws.iter_rows(values_only=True))
    hdr = rows[0]
    return [dict(zip(hdr, r)) for r in rows[1:] if r[0]]


def evaluate_fields(fields: list[ExtractedFieldRecord], key_path: Path = KEY_PATH) -> dict[str, Any]:
    cat = {f.field_name: f for f in load_fields().fields}
    ours = {(r.field_name, r.period): r for r in fields}
    rows_out = []
    for k in load_key(key_path):
        name, period, verdict = k["field_name"], k["period"], k["verdict"]
        spec = cat.get(name)
        group = spec.group if spec else None
        rec = ours.get((name, period))
        if group == "internal":
            kind = "internal_input"
            ok = rec is not None and (rec.value is not None or rec.validation_status == ValidationStatus.MISSING)
            detail = "provided as approved input / flagged" if ok else "absent"
        elif verdict in ("NOT_IN_SOURCE", "MISSING_IN_SOURCES"):
            kind = "abstain"
            ok = rec is None or rec.value is None or rec.validation_status == ValidationStatus.MISSING or (
                rec.method is not None and rec.method.value == "reviewer_input")
            detail = "correctly abstained" if ok else f"invented value {rec.value!r}"
        elif spec is not None and "mainboard" not in spec.profiles:
            kind, ok, detail = "not_applicable", rec is None or rec.value in (None, 0), "field not in mainboard profile"
        elif verdict == "NOT_APPLICABLE" and k["verified_value"] in (None, "", 0):
            kind = "not_applicable"
            ok = rec is None or rec.value in (None, 0, Decimal(0)) or "not applicable" in str(rec.value).lower()
            detail = "n/a"
        else:
            kind = "qualitative" if name in QUALITATIVE else "value"
            ok, detail = compare_qualitative(k, rec) if kind == "qualitative" else compare(k, rec)
        rows_out.append({"field": name, "period": period, "kind": kind,
                         "critical": bool(spec and spec.criticality == "critical"), "ok": ok, "detail": detail,
                         "citation": rec.citation.label() if rec and rec.citation else None,
                         "status": rec.validation_status.value if rec else None})

    def acc(sel):
        n = len(sel)
        return {"n": n, "correct": sum(r["ok"] for r in sel), "pct": round(100 * sum(r["ok"] for r in sel) / n, 1)
                if n else None}

    vals = [r for r in rows_out if r["kind"] == "value"]
    summary = {
        "label": LABEL,
        "value_fields_all": acc(vals),
        "value_fields_critical": acc([r for r in vals if r["critical"]]),
        "qualitative_fields": acc([r for r in rows_out if r["kind"] == "qualitative"]),
        "abstention": acc([r for r in rows_out if r["kind"] == "abstain"]),
        "not_applicable": acc([r for r in rows_out if r["kind"] == "not_applicable"]),
        "internal_inputs": acc([r for r in rows_out if r["kind"] == "internal_input"]),
        "citation_coverage_pct": round(100 * sum(1 for f in fields if f.value is not None and f.citation)
                                       / max(1, sum(1 for f in fields if f.value is not None)), 1),
    }
    return {"summary": summary, "rows": rows_out}


def _metric_candidates(metric: str, basis: str | None) -> list[str]:
    """Answer-key (metric, basis_or_scenario) → possible registry keys, most specific first."""
    from .calculate import metric_key

    b = basis or ""
    out = []
    if metric == "stop_loss_price" and b.startswith("loss_per_share_at_"):
        return [metric_key("stop_loss_per_share", None, b.replace("loss_per_share_at_", ""))]
    if b.startswith("oversubscription_"):
        return [metric_key(metric, scenario=f"oversub_{b.split('_')[1]}")]
    if b in ("lower_band", "upper_band", "anchor_price"):
        out += [metric_key(metric, None, b), metric_key(metric, "FY2026", b)]
    if re.match(r"^(FY\d{4}|STUB_)", b):
        out.append(metric_key(metric, b))
    if b.startswith("internal_") or b == "internal":
        rid = {"limit_regulatory_aggregate_equity": "regulatory_aggregate_equity",
               "limit_regulatory_single_entity": "regulatory_single_entity",
               "limit_internal_single_ipo": "internal_limit_single_ipo",
               "limit_internal_total_ipo": "internal_limit_total_ipo"}.get(metric)
        if rid:
            out.append(metric_key(metric, scenario=rid))
        if b.startswith("internal_"):
            out.append(metric_key(metric, scenario=b.replace("internal_", "internal_limit_")))
    out.append(metric)
    return out


def evaluate_metrics(metrics: list[Any], key_path: Path = KEY_PATH) -> dict[str, Any]:
    """Numerical accuracy: every computed metric the key checks by hand, at full precision (no display rounding)."""
    import openpyxl

    from .calculate import metric_key

    by = {metric_key(m.metric, m.period, m.price_basis, m.scenario): m for m in metrics}
    ws = openpyxl.load_workbook(key_path, read_only=True)["metrics"]
    rows = list(ws.iter_rows(values_only=True))
    hdr = rows[0]
    out = []
    for raw in rows[1:]:
        k = dict(zip(hdr, raw))
        if not k.get("metric"):
            continue
        cands = _metric_candidates(k["metric"], k.get("basis_or_scenario"))
        ours = next((by[c] for c in cands if c in by), None)
        if k.get("verdict") == "NOT_IN_SOURCE":
            ok = ours is None or ours.result is None or ours.exception_status.value != "OK"
            out.append({"metric": k["metric"], "basis": k.get("basis_or_scenario"), "kind": "abstain", "ok": ok,
                        "detail": "flagged, not presented as verified" if ok else "presented as verified"})
            continue
        hv = _num(k.get("hand_value"))
        if ours is None or ours.result is None or hv is None:
            out.append({"metric": k["metric"], "basis": k.get("basis_or_scenario"), "kind": "value", "ok": False,
                        "detail": f"not computed (tried {cands})"})
            continue
        diff = abs(ours.result - hv)
        ok = diff <= Decimal("0.00001") or diff <= abs(hv) * Decimal("0.000001")
        out.append({"metric": k["metric"], "basis": k.get("basis_or_scenario"), "kind": "value", "ok": ok,
                    "detail": f"diff {diff:.2E}", "internal": ours.exception_status.value == "PROVISIONAL"})
    vals = [r for r in out if r["kind"] == "value"]
    return {"label": LABEL, "metrics": {"n": len(vals), "correct": sum(r["ok"] for r in vals)},
            "abstain": {"n": len(out) - len(vals), "correct": sum(r["ok"] for r in out if r["kind"] == "abstain")},
            "rows": out}
