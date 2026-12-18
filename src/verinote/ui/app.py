"""VeriNote review screen (Streamlit). Run with: ./verinote review   (add --demo to mask internal figures)

Screens: Overview · Fields & sources · Policy · Versions · Audit. Query parameters select a screen directly
(?screen=fields&field=pat|FY2026&demo=1), which also makes screenshots reproducible.
"""

from __future__ import annotations

import json
import os
from decimal import Decimal
from pathlib import Path

import pandas as pd
import streamlit as st

from verinote import review as R
from verinote.ingest import document_path, load_manifest
from verinote.mask import MASK, Masker
from verinote.models import ExceptionRecord
from verinote.paths import RUNS_DIR
from verinote.reconcile import load_all_values

st.set_page_config(page_title="VeriNote review", page_icon="📑", layout="wide")

STATUS_ICON = {"VERIFIED": "✅ verified", "CORROBORATED": "✅✅ corroborated", "NEEDS_REVIEW": "🟡 needs review",
               "CONFLICT": "🔴 conflict", "MISSING": "⚪ missing", "OVERRIDDEN": "✏️ overridden",
               "NOT_APPLICABLE": "➖ n/a"}
RULE_COLOR = {"PASS": "#C6EFCE", "FAIL": "#FFC7CE", "CONDITIONAL": "#FFEB9C", "MANUAL_REVIEW": "#E0E0E0"}
OVERALL_COLOR = {"BLOCKED_MANUAL_REVIEW": "#7F7F7F", "POLICY_BREACH": "#C00000", "CONDITIONAL": "#BF8F00",
                 "ALL_CHECKS_PASS": "#548235"}
SCREENS = ["Overview", "Fields & sources", "Policy", "Versions", "Audit"]
SCREEN_KEYS = {"overview": 0, "fields": 1, "policy": 2, "versions": 3, "audit": 4}

st.markdown("""
<style>
.badge {display:inline-block;padding:2px 9px;border-radius:10px;font-size:0.82rem;font-weight:600;color:#fff}
.card {border:1px solid #e3e3e3;border-radius:10px;padding:14px 18px;margin-bottom:10px;background:#fafafa}
.big {font-size:1.6rem;font-weight:700}
.quote {border-left:4px solid #f4b183;padding:6px 12px;background:#fff8f0;font-family:Georgia,serif}
.small {color:#666;font-size:0.85rem}
</style>""", unsafe_allow_html=True)


# ---------------------------------------------------------------- state

qp = st.query_params
cases = sorted(p.name for p in RUNS_DIR.iterdir() if (p / "fields.jsonl").exists()) if RUNS_DIR.exists() else []
if not cases:
    st.error("No pipeline run found. Run `./verinote run` first.")
    st.stop()

with st.sidebar:
    st.markdown("## 📑 VeriNote · review")
    default_case = qp.get("case", os.environ.get("VERINOTE_CASE", "tonbo"))
    case = st.selectbox("Case", cases, index=cases.index(default_case) if default_case in cases else 0)
    demo_default = qp.get("demo", os.environ.get("VERINOTE_DEMO", "0")) in ("1", "true", "yes")
    demo = st.toggle("Demo mode (mask internal bank figures)", value=demo_default)
    reviewer = st.text_input("Reviewer name", value=qp.get("reviewer", "Reviewer"))
    screen = st.radio("Screen", SCREENS, index=SCREEN_KEYS.get(qp.get("screen", "overview"), 0))
    st.divider()

M = Masker(demo)
rd = RUNS_DIR / case
with st.spinner("Preparing version 1 (first open only)…"):
    current = R.ensure_baseline(case)
vers = R.versions(case)
current = vers[-1]
with st.sidebar:
    st.markdown(f"**Version** v{current} · {len(vers)} version(s)")
    if demo:
        st.caption(f"Demo mode: internal figures shown as {MASK}; confidential page images hidden.")
    st.caption("VeriNote prepares and checks. The Investment Committee decides.")


@st.cache_data(show_spinner=False)
def manifest(case: str) -> dict[str, dict]:
    return {d.doc_id: {"path": str(document_path(d)), "conf": d.confidentiality.value, "type": d.doc_type.value}
            for d in load_manifest(RUNS_DIR / case)}


@st.cache_data(show_spinner=False)
def render_page(path: str, pdf_page: int, bbox: tuple | None, zoom: float = 1.7, crop: bool = False) -> bytes:
    """The source page with the extracted value boxed. crop=True: a band around the value, zoomed in."""
    import pymupdf

    with pymupdf.open(path) as doc:
        page = doc[pdf_page - 1]
        clip = None
        if bbox:
            r = pymupdf.Rect(*bbox)
            pad = 3
            r = pymupdf.Rect(r.x0 - pad, r.y0 - pad, r.x1 + pad, r.y1 + pad)
            page.draw_rect(r, color=(0.9, 0.3, 0), fill=(1, 0.85, 0), fill_opacity=0.35, width=1.8)
            if crop:
                pr = page.rect
                clip = pymupdf.Rect(pr.x0, max(pr.y0, r.y0 - 150), pr.x1, min(pr.y1, r.y1 + 150))
                zoom = 2.4
        return page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=clip).tobytes("png")


def load_jsonl(name: str) -> list[dict]:
    p = rd / name
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


def badge(text: str, color: str) -> str:
    return f'<span class="badge" style="background:{color}">{text}</span>'


def fmt_value(r: dict) -> str:
    v = r.get("value")
    if v is None:
        return "—"
    if isinstance(v, list):
        return f"<table: {len(v)} rows>" if v and isinstance(v[0], dict) else "; ".join(map(str, v))[:160]
    unit = r.get("unit")
    if unit == "INR_crore":
        try:
            return f"₹{Decimal(str(v)):,.2f} cr"
        except Exception:  # noqa: BLE001
            return str(v)
    if unit == "shares":
        try:
            return f"{int(Decimal(str(v))):,}"
        except Exception:  # noqa: BLE001
            return str(v)
    return str(v)


summary = json.loads((rd / "policy_summary.json").read_text(encoding="utf-8"))
fields = [r.model_dump(mode="json") for r in load_all_values(rd)]
metrics = load_jsonl("metrics.jsonl")
tests = load_jsonl("compliance.jsonl")
exceptions = [ExceptionRecord.model_validate(e) for e in load_jsonl("exceptions.jsonl")]
exc_by_field: dict[str, list[ExceptionRecord]] = {}
for e in exceptions:
    exc_by_field.setdefault(e.subject.split("[")[0], []).append(e)
issuer = next((f["value"] for f in fields if f["field_name"] == "issuer_name"), case)


def overall_banner() -> None:
    o, u = summary["overall"], summary["status_if_unblocked"]
    c = summary["counts"]
    st.markdown(
        f'<div class="card"><span class="small">Overall policy status</span><br>'
        f'{badge(o, OVERALL_COLOR.get(o, "#555"))} &nbsp; <span class="small">if unblocked:</span> '
        f'{badge(u, OVERALL_COLOR.get(u, "#555"))}<br><span class="small">{c["PASS"]} pass · {c["FAIL"]} fail · '
        f'{c["CONDITIONAL"]} conditional · {c["MANUAL_REVIEW"]} manual review · '
        f'{summary["attestations"]["pending"]} reviewer confirmations pending</span></div>', unsafe_allow_html=True)


# ---------------------------------------------------------------- Overview

if screen == "Overview":
    st.markdown(f"# {issuer}")
    st.caption(f"IPO appraisal draft · version v{current} · case `{case}`")
    overall_banner()
    for r in summary.get("reasons", []):
        st.markdown(f"- {M.scrub(r)}")
    par = json.loads((rd / "parity.json").read_text()) if (rd / "parity.json").exists() else {}
    ic = json.loads((rd / "ic_sections.json").read_text()) if (rd / "ic_sections.json").exists() else {}
    cols = st.columns(5)
    valued = [f for f in fields if f.get("value") is not None]
    cols[0].metric("Field values", len(fields), f"{sum(1 for f in valued if f.get('citation'))} cited")
    cols[1].metric("Exceptions", len(exceptions), f"{sum(e.blocks_conclusion for e in exceptions)} blocking",
                   delta_color="inverse")
    cols[2].metric("Metrics (Decimal)", len(metrics))
    if par:
        cols[3].metric("Excel = Python", f"{par['matched']}/{par['checked']}")
    if ic:
        cols[4].metric("IC note sections", f"{ic['completeness']['populated']}/{ic['completeness']['scored']}",
                       "+2 left blank for the committee", delta_color="off")
    st.subheader("Valuation at the price band")
    mk = {(m["metric"], m.get("period"), m.get("price_basis")): m for m in metrics}
    rows = []
    for label, mid, per in (("Market cap", "market_cap_post", None), ("Issue size", "issue_size", None),
                            ("P/E (reported diluted EPS)", "pe", "FY2026"), ("P/B", "pb", "FY2026"),
                            ("EV / EBITDA", "ev_ebitda", "FY2026"), ("Market cap / sales", "mcap_to_sales", "FY2026")):
        rows.append([label] + [M.metric_value(mid, (mk.get((mid, per, b)) or {}).get("display"))
                               for b in ("lower_band", "upper_band", "anchor_price")])
    st.dataframe(pd.DataFrame(rows, columns=["Metric", "Lower band", "Upper band", "Anchor price"]),
                 hide_index=True, use_container_width=True)
    if summary.get("by_scenario"):
        st.subheader("What the result looks like after allotment")
        sc = summary["by_scenario"]
        st.dataframe(pd.DataFrame(
            [{"Oversubscription": t.replace("oversub_", ""), "Status if unblocked": v["status_if_unblocked"],
              "Still conditional": ", ".join(v["conditional"]), "Manual review": ", ".join(v["manual_review"]),
              "Changed vs full allotment": ", ".join(v["changed"])} for t, v in sc.items()]),
            hide_index=True, use_container_width=True)
    if not demo:
        st.subheader("Outputs")
        meta = R.version_meta(case, current).get("outputs", {})
        c1, c2, c3 = st.columns(3)
        for col, k, label in ((c1, "xlsx", "IPO Working (.xlsx)"), (c2, "docx", "IC Note (.docx)"),
                              (c3, "exceptions", "Exception report (.md)")):
            p = meta.get(k)
            if p and Path(p).exists():
                col.download_button(label, Path(p).read_bytes(), file_name=Path(p).name, key=f"dl_{k}")

# ---------------------------------------------------------------- Fields & sources

elif screen == "Fields & sources":
    st.markdown("# Fields & sources")
    st.caption("Every value with its status, confidence and source. Select a row to see the source page.")
    f1, f2, f3 = st.columns([2, 2, 1])
    search = f1.text_input("Search field", value=qp.get("q", ""))
    statuses = sorted({f["validation_status"] for f in fields})
    pick = f2.multiselect("Status", statuses, default=[])
    only_exc = f3.toggle("Only with exceptions", value=False)
    rows = []
    for f in fields:
        if search and search.lower() not in f["field_name"].lower():
            continue
        if pick and f["validation_status"] not in pick:
            continue
        ex = exc_by_field.get(f["field_name"], [])
        if only_exc and not ex:
            continue
        cit = f.get("citation") or {}
        internal = M.is_internal_field(f["field_name"])
        rows.append({"Field": f["field_name"], "Period": f["period"],
                     "Value": MASK if demo and internal else M.scrub(fmt_value(f)),
                     "Status": STATUS_ICON.get(f["validation_status"], f["validation_status"]),
                     "Confidence": float(f.get("confidence") or 0),
                     "Exceptions": (f"⚠️ {len(ex)}" if ex else ""),
                     "Source": M.scrub(f"{cit.get('source_file', '')} p. {cit.get('printed_page') or cit.get('pdf_page') or ''}")
                     if cit else (f.get("page_or_section") or ""),
                     "_key": f"{f['field_name']}|{f['period']}"})
    df = pd.DataFrame(rows)
    left, right = st.columns([5, 4])
    with left:
        sel = st.dataframe(df.drop(columns=["_key"]), hide_index=True, use_container_width=True, height=620,
                           on_select="rerun", selection_mode="single-row",
                           column_config={"Confidence": st.column_config.ProgressColumn(
                               "Confidence", min_value=0.0, max_value=1.0, format="%.2f")})
    chosen = None
    if sel and sel.selection and sel.selection.rows:
        chosen = df.iloc[sel.selection.rows[0]]["_key"]
    elif qp.get("field") and not df.empty and qp.get("field") in set(df["_key"]):
        chosen = qp.get("field")
    with right:
        if not chosen:
            st.info("Select a field to see its source page, quote and exceptions.")
        else:
            fname, period = chosen.split("|", 1)
            f = next(x for x in fields if x["field_name"] == fname and x["period"] == period)
            internal = M.is_internal_field(fname)
            cit = f.get("citation") or {}
            st.markdown(f"### `{fname}` · {period}")
            st.markdown(
                f'<div class="card"><div class="big">{MASK if demo and internal else M.scrub(fmt_value(f))}</div>'
                f'<span class="small">{STATUS_ICON.get(f["validation_status"], "")} · confidence '
                f'{float(f.get("confidence") or 0):.2f} · unit {f.get("unit") or "—"} · printed as '
                f'"{MASK if demo and internal else M.scrub(f.get("raw_value") or "")}" '
                f'{("(" + f["raw_unit"] + ")") if f.get("raw_unit") else ""} · method {f.get("method") or "—"}</span>'
                "</div>", unsafe_allow_html=True)
            if cit.get("quote"):
                q = MASK if demo and internal else M.scrub(cit["quote"])
                st.markdown(f'<div class="quote">“{q[:600]}”</div>', unsafe_allow_html=True)
            if f.get("note"):
                st.caption(MASK if demo and internal else M.scrub(f["note"]))
            for e in exc_by_field.get(fname, []):
                st.warning(f"**{e.category.value}** ({e.severity.value}"
                           f"{', blocks conclusion' if e.blocks_conclusion else ''}): {M.scrub(e.message)}")
            if f.get("corroborations"):
                st.caption("Corroborated by: " + "; ".join(
                    f"{c['source_file']} p. {c.get('printed_page') or c.get('pdf_page')}" for c in f["corroborations"]))
            man = manifest(case)
            doc = man.get(cit.get("doc_id", ""))
            if doc and cit.get("pdf_page") and doc["path"].lower().endswith(".pdf"):
                if M.page_allowed(doc["conf"]):
                    bb = tuple(cit["bbox"]) if cit.get("bbox") else None
                    cap = (f"{cit['source_file']} · PDF page {cit['pdf_page']}"
                           f"{' · printed page ' + str(cit['printed_page']) if cit.get('printed_page') else ''}"
                           f"{' · highlighted: the extracted value' if bb else ''}")
                    st.image(render_page(doc["path"], int(cit["pdf_page"]), bb, crop=bool(bb)), caption=cap,
                             use_container_width=True)
                    if bb:
                        with st.expander("Show the full page"):
                            st.image(render_page(doc["path"], int(cit["pdf_page"]), bb), use_container_width=True)
                else:
                    st.info(f"Source page hidden in demo mode ({doc['conf']} document).")
            elif cit:
                st.caption(f"Source: {M.scrub(cit.get('source_file'))} {M.scrub(cit.get('section') or '')}")
            if not isinstance(f.get("value"), list):
                st.divider()
                st.markdown("**Correct this value**")
                with st.form(f"ovr_{chosen}"):
                    nv = st.text_input("New value", placeholder="e.g. 49.00 (same unit as shown)")
                    reason = st.text_area("Reason (required)", placeholder="What you checked, and where")
                    go = st.form_submit_button("Override and regenerate", type="primary")
                if go:
                    try:
                        with st.spinner("Recomputing metrics, policy and outputs…"):
                            res = R.apply_override(case, fname, period, nv, reason, reviewer)
                        st.success(f"Saved as v{res['version']}. Overall: {res['summary']['overall']}. "
                                   "See Versions for the diff.")
                        st.rerun()
                    except R.ReviewError as e:
                        st.error(str(e))
                if f["validation_status"] == "OVERRIDDEN":
                    with st.form(f"rev_{chosen}"):
                        reason = st.text_input("Reason for reverting to the extracted value")
                        if st.form_submit_button("Revert override"):
                            try:
                                R.remove_override(case, fname, period, reason, reviewer)
                                st.rerun()
                            except R.ReviewError as e:
                                st.error(str(e))

# ---------------------------------------------------------------- Policy

elif screen == "Policy":
    st.markdown("# Investment Policy compliance")
    overall_banner()
    rules = [t for t in tests if not t["requires_attestation"]]
    atts = [t for t in tests if t["requires_attestation"]]
    df = pd.DataFrame([{"Status": t["status"], "Rule": M.rule_text(t["rule_id"], t["rule"], kind="rule"),
                        "Policy clause": t["policy_clause"],
                        "Threshold": M.rule_text(t["rule_id"], t["threshold"], kind="threshold"),
                        "Actual": M.rule_text(t["rule_id"], t["actual_value"], kind="actual"),
                        "Note": M.rule_text(t["rule_id"], t.get("reviewer_note"), kind="note"),
                        "Flags": "⚠️ unapproved inputs" if t.get("input_flags") else ""} for t in rules])
    st.dataframe(df.style.map(lambda v: f"background-color:{RULE_COLOR.get(v, '')}", subset=["Status"]),
                 hide_index=True, use_container_width=True, height=470)
    st.subheader(f"Reviewer confirmations ({summary['attestations']['given']} given, "
                 f"{summary['attestations']['pending']} pending)")
    st.caption("Qualitative conditions need a named reviewer's confirmation with evidence. Each confirmation is "
               "audited and regenerates the outputs.")
    for t in atts:
        done = t["status"] == "PASS"
        head = f"{'✅' if done else '⏳'} {M.scrub(t['rule'])} — {t['policy_clause']}"
        with st.expander(head, expanded=(not done and qp.get("open") == t["rule_id"])):
            if t.get("actual_value"):
                st.markdown(f"**Evidence from the sources:** {M.scrub(t['actual_value'])}")
            for c in t.get("evidence", [])[:3]:
                if c.get("doc_id", "").startswith("RHP"):
                    st.caption(f"Read: {c['source_file']} p. {c.get('printed_page') or c.get('pdf_page')}")
            if done:
                st.success(f"Confirmed by {t.get('attested_by')} — {M.scrub(t.get('reviewer_note') or '')}")
            else:
                with st.form(f"att_{t['rule_id']}"):
                    reason = st.text_input("Evidence / reason (required)", key=f"r_{t['rule_id']}")
                    if st.form_submit_button("Confirm", type="primary"):
                        try:
                            with st.spinner("Recording confirmation and regenerating…"):
                                res = R.attest(case, t["rule_id"], reviewer, reason)
                            st.success(f"Confirmed (v{res['version']}). Overall: {res['summary']['overall']}.")
                            st.rerun()
                        except R.ReviewError as e:
                            st.error(str(e))
    if summary.get("by_scenario"):
        st.subheader("Status at each allotment scenario")
        sc = summary["by_scenario"]
        st.dataframe(pd.DataFrame([{"Oversubscription": t.replace("oversub_", ""),
                                    "Status if unblocked": v["status_if_unblocked"],
                                    "Changed vs full allotment": "; ".join(
                                        f"{k}: {x.split(' (')[0]}" for k, x in v["changed"].items())}
                                   for t, v in sc.items()]), hide_index=True, use_container_width=True)

# ---------------------------------------------------------------- Versions

elif screen == "Versions":
    st.markdown("# Versions")
    meta_rows = []
    for v in vers:
        m = R.version_meta(case, v)
        meta_rows.append({"Version": f"v{v}", "Action": m.get("action"), "By": m.get("by"),
                          "When (UTC)": (m.get("at") or "")[:19].replace("T", " "),
                          "Target": M.scrub(m.get("target") or ""), "Reason": M.scrub(m.get("reason"))})
    st.dataframe(pd.DataFrame(meta_rows), hide_index=True, use_container_width=True)
    if len(vers) < 2:
        st.info("Only one version so far. Override a value or confirm a condition to create v2.")
    else:
        c1, c2 = st.columns(2)
        a = c1.selectbox("Compare", vers, index=max(0, len(vers) - 2) if not qp.get("a") else vers.index(int(qp["a"])),
                         format_func=lambda v: f"v{v}")
        b = c2.selectbox("with", vers, index=len(vers) - 1 if not qp.get("b") else vers.index(int(qp["b"])),
                         format_func=lambda v: f"v{v}")
        d = R.diff(case, a, b)
        o = d["overall"]
        st.markdown(f'<div class="card">Overall: {badge(o["before"] or "-", OVERALL_COLOR.get(o["before"], "#555"))}'
                    f' → {badge(o["after"] or "-", OVERALL_COLOR.get(o["after"], "#555"))} · if unblocked '
                    f'{o["if_unblocked_before"]} → {o["if_unblocked_after"]} · confirmations pending '
                    f'{o["pending_before"]} → {o["pending_after"]}</div>', unsafe_allow_html=True)
        st.subheader(f"Fields changed ({len(d['fields'])})")
        if d["fields"]:
            st.dataframe(pd.DataFrame([{"Field": x["field"],
                                        "Before": MASK if demo and M.is_internal_field(x["field"].split("[")[0])
                                        else M.scrub(x["before"]),
                                        "After": MASK if demo and M.is_internal_field(x["field"].split("[")[0])
                                        else M.scrub(x["after"]),
                                        "Status": x["status"], "Note": M.scrub(x["note"])} for x in d["fields"]]),
                         hide_index=True, use_container_width=True)
        st.subheader(f"Metrics changed ({len(d['metrics'])})")
        if d["metrics"]:
            st.dataframe(pd.DataFrame([{"Metric": x["metric"],
                                        "Before": M.metric_value(x["metric"], x["before"]),
                                        "After": M.metric_value(x["metric"], x["after"]), "Status": x["status"]}
                                       for x in d["metrics"]]), hide_index=True, use_container_width=True)
        st.subheader(f"Policy results changed ({len(d['policy'])})")
        if d["policy"]:
            st.dataframe(pd.DataFrame([{"Rule": x["rule"], "Before": x["before"], "After": x["after"],
                                        "Actual before": M.rule_text(x["rule"], x["actual_before"], kind="actual"),
                                        "Actual after": M.rule_text(x["rule"], x["actual_after"], kind="actual"),
                                        "Confirmed by": x["by"] or ""} for x in d["policy"]]),
                         hide_index=True, use_container_width=True)
    with st.form("approve"):
        st.markdown(f"**Approve v{current} for submission to the Investment Committee**")
        st.caption("Records the reviewer's approval of this draft in the audit log. It is not an investment decision.")
        reason = st.text_input("Approval note (required)")
        if st.form_submit_button("Approve this version"):
            try:
                R.approve(case, reviewer, reason)
                st.success(f"v{current} approved by {reviewer}.")
            except R.ReviewError as e:
                st.error(str(e))

# ---------------------------------------------------------------- Audit

elif screen == "Audit":
    st.markdown("# Audit trail")
    st.caption("Append-only and hash-chained: each event stores the hash of the one before it, so changing or "
               "deleting any past event breaks the chain. Newest first.")
    from verinote.audit import AuditLog

    evs = AuditLog(rd / "audit.jsonl").events()

    def show(v, target):
        if v is None:
            return ""
        fld = (target or "").split(":", 1)[-1].split("|")[0]
        if demo and M.is_internal_field(fld):
            return MASK
        s = v if isinstance(v, str) else json.dumps(v, default=str, ensure_ascii=False)
        return M.scrub(s[:140])

    st.dataframe(pd.DataFrame([{"v": e.version, "When (UTC)": e.timestamp.strftime("%Y-%m-%d %H:%M:%S"),
                                "Actor": e.actor, "Action": e.action, "Target": M.scrub(e.target),
                                "Before": show(e.before_value, e.target), "After": show(e.after_value, e.target),
                                "Reason": M.scrub(e.reason), "Hash": (e.hash or "")[:12] + "…",
                                "Prev": e.prev_hash[:12] + "…"} for e in reversed(evs)]),
                 hide_index=True, use_container_width=True, height=320)
    c1, c2 = st.columns(2)
    if c1.button("🔒 Verify chain", type="primary") or qp.get("verify") == "1":
        r = R.verify_audit(case)
        if r["ok"]:
            c1.success(f"Chain intact: {r['events']} events, every hash recomputed and linked. "
                       f"Head {r['head'][:16]}…")
        else:
            c1.error(f"Chain broken at event {r['broken_at']}: {r['why']}")
    if c2.button("🧪 Tamper test (on a scratch copy)") or qp.get("tamper") == "1":
        r = R.tamper_test(case)
        if r.get("ok") is False:
            c2.warning(f"Edited event {r['edited_event']} in a copy of the log → verification failed at event "
                       f"{r['detected_at']}. The real log is untouched.")
        else:
            c2.info(str(r))
