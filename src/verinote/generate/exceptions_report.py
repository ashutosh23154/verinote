"""Exception report (Markdown): everything a reviewer must look at before the note can go to committee."""

from __future__ import annotations

import datetime as dt
from collections import defaultdict
from pathlib import Path

from ..models import ValidationStatus


def build_exception_report(case, fields, metrics, tests, summary, exceptions, version: int, out: Path) -> None:
    L = [f"# Exception report: {case} (v{version})", "",
         (f"Generated {dt.datetime.now(dt.UTC):%Y-%m-%d %H:%M} UTC. Overall policy status: **{summary['overall']}** "
         f"(if unblocked: {summary['status_if_unblocked']})."), ""]
    if summary.get("reasons"):
        L += ["## Why the conclusion is blocked", ""] + [f"- {r}" for r in summary["reasons"]] + [""]
    by = defaultdict(list)
    for e in exceptions:
        by[e.category.value].append(e)
    L += ["## Data exceptions", "", "| Id | Category | Severity | Subject | Blocks | Message |", "|---|---|---|---|---|---|"]
    for cat in sorted(by):
        for e in by[cat]:
            L.append(f"| {e.exception_id} | {cat} | {e.severity.value} | `{e.subject}` | "
                     f"{'yes' if e.blocks_conclusion else 'no'} | {e.message} |")
    L += ["", "## Policy results needing attention", "", "| Rule | Status | Clause | Note |", "|---|---|---|---|"]
    for t in tests:
        if t.status.value != "PASS" or t.input_flags:
            note = (t.reviewer_note or "") + (f" Inputs flagged: {len(t.input_flags)}." if t.input_flags else "")
            L.append(f"| {t.rule_id} | {t.status.value} | {t.policy_clause} | {note.strip()} |")
    L += ["", "## Calculations that could not be completed", ""]
    bad = [m for m in metrics if m.exception_status.value not in ("OK", "PROVISIONAL")]
    L += [f"- `{m.metric}` {m.period or ''} {m.price_basis or m.scenario or ''}: {m.exception_status.value} "
          f"({m.inputs.get('_note', '')})" for m in bad] or ["- none"]
    prov = sorted({m.metric for m in metrics if m.exception_status.value == "PROVISIONAL"})
    L += ["", f"Provisional (rest on unapproved inputs): {', '.join(prov) or 'none'}.", ""]
    L += ["## Low-confidence and unverified values", ""]
    low = [f for f in fields if f.validation_status in (ValidationStatus.NEEDS_REVIEW, ValidationStatus.CONFLICT)]
    L += [f"- `{f.field_name}` [{f.period}]: {f.validation_status.value}; {(f.note or '').split(';')[0]}" for f in low] \
        or ["- none"]
    L += ["", "## Market data freshness", "",
          ("Market data comes only from the dated snapshots in the case package; no live data is used. The grey-market "
          "premium has no dated snapshot and is shown as unverified, never used in a policy test."), ""]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(L) + "\n", encoding="utf-8")
