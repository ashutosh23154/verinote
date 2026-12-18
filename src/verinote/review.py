"""Task 6: reviewer actions. Correct (override with reason), confirm qualitative checks, approve, regenerate,
compare versions, verify the audit chain. Used by the Streamlit screen and the CLI.

Every state-changing action:
1. appends a hash-chained AuditEvent (actor, timestamp, before, after, reason, version);
2. recomputes metrics and policy tests from the effective values;
3. regenerates the IPO Working, IC Note and exception report as a new version;
4. snapshots that version under runs/<case>/versions/v<N>/ so any two versions can be compared.
"""

from __future__ import annotations

import datetime as dt
import json
import shutil
from decimal import Decimal
from pathlib import Path
from typing import Any

from .audit import AuditLog
from .calculate import Calculator, metric_key, write_metrics
from .catalogue import load_policy
from .models import AuditEvent
from .overrides import coerce, key, load_overrides, save_overrides
from .paths import RUNS_DIR
from .policy import PolicyEngine, load_attestations, overall_status, write_policy
from .reconcile import load_all_values

SNAPSHOT_FILES = ["metrics.jsonl", "compliance.jsonl", "policy_summary.json", "overrides.json", "attestations.json",
                  "ic_sections.json", "parity.json"]


class ReviewError(ValueError):
    pass


def run_dir(case: str) -> Path:
    return RUNS_DIR / case


def versions(case: str) -> list[int]:
    vdir = run_dir(case) / "versions"
    if not vdir.exists():
        return []
    return sorted(int(p.name[1:]) for p in vdir.iterdir() if p.is_dir() and p.name[1:].isdigit())


def version_meta(case: str, v: int) -> dict[str, Any]:
    p = run_dir(case) / "versions" / f"v{v}" / "meta.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def _snapshot(case: str, v: int, meta: dict[str, Any]) -> None:
    rd = run_dir(case)
    dest = rd / "versions" / f"v{v}"
    dest.mkdir(parents=True, exist_ok=True)
    for name in SNAPSHOT_FILES:
        if (rd / name).exists():
            shutil.copy2(rd / name, dest / name)
    with (dest / "fields_effective.jsonl").open("w", encoding="utf-8") as fh:
        for r in load_all_values(rd):
            fh.write(json.dumps(r.model_dump(mode="json"), ensure_ascii=False) + "\n")
    (dest / "meta.json").write_text(json.dumps({"version": v, **meta}, indent=1, default=str), encoding="utf-8")


def recompute(case: str, version: int, *, generate_outputs: bool = True) -> dict[str, Any]:
    """Metrics → policy → outputs from the current effective values."""
    rd = run_dir(case)
    values = load_all_values(rd)
    metrics = Calculator(values).run()
    write_metrics(rd, metrics)
    clauses = rd / "policy_clauses.json"
    tests = PolicyEngine(values, metrics, attestations=load_attestations(rd),
                         clause_text=json.loads(clauses.read_text(encoding="utf-8")) if clauses.exists() else {}).run()
    summary = overall_status(tests)
    write_policy(rd, tests, summary)
    out: dict[str, Any] = {"summary": summary}
    if generate_outputs:
        from .generate.parity import check_parity
        from .generate.run import generate

        res = generate(case, rd, version=version)
        par = check_parity(res["xlsx"], res["parity"])
        (rd / "parity.json").write_text(json.dumps(par, indent=1), encoding="utf-8")
        (rd / "ic_sections.json").write_text(json.dumps(res["ic"], indent=1, default=str), encoding="utf-8")
        out.update({"xlsx": str(res["xlsx"]), "docx": str(res["docx"]), "exceptions": str(res["exceptions"]),
                    "parity": par, "completeness": res["ic"]["completeness"]})
    return out


def ensure_baseline(case: str, *, generate_outputs: bool = True) -> int:
    """Create v1 from the pipeline run if no version exists yet."""
    if versions(case):
        return versions(case)[-1]
    res = recompute(case, 1, generate_outputs=generate_outputs)
    _snapshot(case, 1, {"action": "PIPELINE_RUN", "by": "system", "at": dt.datetime.now(dt.UTC).isoformat(),
                        "reason": "Initial automated draft", "outputs": {k: res.get(k) for k in ("xlsx", "docx",
                                                                                                  "exceptions")}})
    return 1


def _new_version(case: str, action: str, by: str, reason: str, target: str, before: Any, after: Any,
                 generate_outputs: bool) -> dict[str, Any]:
    v = (versions(case) or [ensure_baseline(case, generate_outputs=generate_outputs)])[-1] + 1
    ev = AuditLog(run_dir(case) / "audit.jsonl").append(by, action, version=v, target=target, before_value=before,
                                                        after_value=after, reason=reason)
    res = recompute(case, v, generate_outputs=generate_outputs)
    _snapshot(case, v, {"action": action, "by": by, "at": ev.timestamp.isoformat(), "reason": reason,
                        "target": target, "outputs": {k: res.get(k) for k in ("xlsx", "docx", "exceptions")}})
    return {"version": v, "event": ev, **res}


def _require(by: str, reason: str) -> None:
    if not (by or "").strip():
        raise ReviewError("Reviewer name is required.")
    if not (reason or "").strip() or len(reason.strip()) < 5:
        raise ReviewError("A reason is required (at least a few words: what you checked and why).")


def apply_override(case: str, field: str, period: str, value: str, reason: str, by: str, *,
                   generate_outputs: bool = True) -> dict[str, Any]:
    _require(by, reason)
    rd = run_dir(case)
    extracted = {(r.field_name, r.period): r for r in load_all_values(rd, apply_overrides=False)}
    rec = extracted.get((field, period))
    if rec is None:
        raise ReviewError(f"Unknown field {field}[{period}].")
    if isinstance(rec.value, list):
        raise ReviewError("Tables and lists cannot be overridden here; correct the source rows instead.")
    try:
        new = coerce(str(value), rec.value)
    except ValueError as e:
        raise ReviewError(str(e)) from None
    data = load_overrides(rd)
    k = key(field, period)
    before = data.get(k, {}).get("value", rec.value)
    data[k] = {"value": str(new), "reason": reason.strip(), "by": by.strip(),
               "at": dt.datetime.now(dt.UTC).isoformat(), "extracted": str(rec.value)}
    save_overrides(rd, data)
    return _new_version(case, "OVERRIDE", by.strip(), reason.strip(), f"field:{k}", str(before), str(new),
                        generate_outputs)


def remove_override(case: str, field: str, period: str, reason: str, by: str, *,
                    generate_outputs: bool = True) -> dict[str, Any]:
    _require(by, reason)
    rd = run_dir(case)
    data = load_overrides(rd)
    k = key(field, period)
    if k not in data:
        raise ReviewError("No override to remove.")
    before = data.pop(k)
    save_overrides(rd, data)
    return _new_version(case, "REVERT_OVERRIDE", by.strip(), reason.strip(), f"field:{k}", before.get("value"),
                        before.get("extracted"), generate_outputs)


def attest(case: str, rule_id: str, by: str, reason: str, *, generate_outputs: bool = True) -> dict[str, Any]:
    _require(by, reason)
    valid = {a["rule_id"] for p in load_policy()["profiles"].values() for a in p.get("attestations", [])}
    if rule_id not in valid:
        raise ReviewError(f"Unknown attestation '{rule_id}'.")
    rd = run_dir(case)
    path = rd / "attestations.json"
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    before = data.get(rule_id)
    data[rule_id] = {"by": by.strip(), "at": dt.datetime.now(dt.UTC).isoformat(), "note": reason.strip()}
    path.write_text(json.dumps(data, indent=1), encoding="utf-8")
    return _new_version(case, "ATTEST", by.strip(), reason.strip(), f"policy:{rule_id}", before, data[rule_id],
                        generate_outputs)


def approve(case: str, by: str, reason: str) -> AuditEvent:
    """Record that a reviewer approved the current version for submission. It does not decide the investment."""
    _require(by, reason)
    v = (versions(case) or [ensure_baseline(case)])[-1]
    return AuditLog(run_dir(case) / "audit.jsonl").append(by.strip(), "APPROVE", version=v,
                                                          target=f"version:v{v}", reason=reason.strip())


# ---------------------------------------------------------------- diff


def _load_version(case: str, v: int) -> dict[str, Any]:
    d = run_dir(case) / "versions" / f"v{v}"

    def jl(name):
        p = d / name
        return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []

    summ = d / "policy_summary.json"
    return {"fields": jl("fields_effective.jsonl"), "metrics": jl("metrics.jsonl"), "tests": jl("compliance.jsonl"),
            "summary": json.loads(summ.read_text(encoding="utf-8")) if summ.exists() else {}}


def diff(case: str, a: int, b: int) -> dict[str, Any]:
    A, B = _load_version(case, a), _load_version(case, b)

    def fmap(rows):
        return {(r["field_name"], r["period"]): r for r in rows}

    def mmap(rows):
        return {metric_key(r["metric"], r.get("period"), r.get("price_basis"), r.get("scenario")): r for r in rows}

    fa, fb = fmap(A["fields"]), fmap(B["fields"])
    fields = [{"field": f"{k[0]}[{k[1]}]", "before": fa[k]["value"], "after": fb[k]["value"],
               "status": f"{fa[k]['validation_status']} → {fb[k]['validation_status']}", "note": fb[k].get("note")}
              for k in fb if k in fa and (fa[k]["value"] != fb[k]["value"]
                                          or fa[k]["validation_status"] != fb[k]["validation_status"])]
    ma, mb = mmap(A["metrics"]), mmap(B["metrics"])
    metrics = []
    for k in mb:
        x, y = ma.get(k), mb[k]
        if x is None:
            continue
        rx, ry = x.get("result"), y.get("result")
        changed = (rx is None) != (ry is None) or (rx is not None and ry is not None and
                                                    abs(Decimal(rx) - Decimal(ry)) > Decimal("1e-12"))
        if changed or x.get("exception_status") != y.get("exception_status"):
            metrics.append({"metric": k, "unit": y.get("unit"), "before": x.get("display"), "after": y.get("display"),
                            "status": f"{x.get('exception_status')} → {y.get('exception_status')}"})
    ta, tb = {t["rule_id"]: t for t in A["tests"]}, {t["rule_id"]: t for t in B["tests"]}
    policy = [{"rule": k, "before": ta[k]["status"], "after": tb[k]["status"], "actual_before": ta[k].get("actual_value"),
               "actual_after": tb[k].get("actual_value"), "by": tb[k].get("attested_by")}
              for k in tb if k in ta and (ta[k]["status"] != tb[k]["status"]
                                          or ta[k].get("actual_value") != tb[k].get("actual_value"))]
    sa, sb = A["summary"], B["summary"]
    return {"a": a, "b": b, "fields": fields, "metrics": metrics, "policy": policy,
            "overall": {"before": sa.get("overall"), "after": sb.get("overall"),
                        "if_unblocked_before": sa.get("status_if_unblocked"),
                        "if_unblocked_after": sb.get("status_if_unblocked"),
                        "pending_before": sa.get("attestations", {}).get("pending"),
                        "pending_after": sb.get("attestations", {}).get("pending")}}


# ---------------------------------------------------------------- audit


def verify_audit(case: str) -> dict[str, Any]:
    """Recompute every hash; report the first event where the chain breaks."""
    events = AuditLog(run_dir(case) / "audit.jsonl").events()
    prev = "0" * 64
    for i, ev in enumerate(events):
        if ev.prev_hash != prev:
            return {"ok": False, "events": len(events), "broken_at": i, "why": "link to previous event broken"}
        if ev.hash != ev.compute_hash():
            return {"ok": False, "events": len(events), "broken_at": i, "why": "event content changed after sealing"}
        prev = ev.hash
    return {"ok": True, "events": len(events), "head": prev}


def tamper_test(case: str) -> dict[str, Any]:
    """Demo: change one past event in a scratch copy of the log and show that verification catches it."""
    import tempfile

    src = run_dir(case) / "audit.jsonl"
    lines = src.read_text(encoding="utf-8").splitlines()
    if len(lines) < 2:
        return {"ok": None, "why": "need at least two events"}
    idx = len(lines) // 2
    ev = json.loads(lines[idx])
    ev["reason"] = (ev.get("reason") or "") + " [edited after the fact]"
    lines[idx] = json.dumps(ev, ensure_ascii=False)
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "audit.jsonl"
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        evs = AuditLog(p).events()
    prev = "0" * 64
    for i, e in enumerate(evs):
        if e.prev_hash != prev or e.hash != e.compute_hash():
            return {"ok": False, "edited_event": idx, "detected_at": i}
        prev = e.hash
    return {"ok": True, "edited_event": idx, "detected_at": None}
