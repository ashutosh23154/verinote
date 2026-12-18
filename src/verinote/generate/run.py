"""Generate the outputs for a run: IPO Working (xlsx), IC Note (docx), exception report (md + xlsx sheet)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..calculate import load_metrics_jsonl
from ..catalogue import load_policy
from ..models import ComplianceTestRecord, ExceptionRecord
from ..overrides import load_overrides
from ..paths import REPO_ROOT
from ..reconcile import load_all_values

OUTPUTS = REPO_ROOT / "outputs"


def load_run(run_dir: Path) -> dict[str, Any]:
    def jl(name, model):
        p = run_dir / name
        return [model.model_validate_json(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] \
            if p.exists() else []

    audit_p = run_dir / "audit.jsonl"
    return {
        "fields": load_all_values(run_dir, apply_overrides=False),  # Excel shows extracted and override side by side
        "metrics": load_metrics_jsonl(run_dir),
        "tests": jl("compliance.jsonl", ComplianceTestRecord),
        "exceptions": jl("exceptions.jsonl", ExceptionRecord),
        "summary": json.loads((run_dir / "policy_summary.json").read_text(encoding="utf-8")),
        "audit": [json.loads(x) for x in audit_p.read_text(encoding="utf-8").splitlines() if x.strip()]
        if audit_p.exists() else [],
        "overrides": load_overrides(run_dir),
    }


def policy_params(profile: str = "mainboard") -> dict[str, Any]:
    """Percentages referenced by limit formulas, by name ({rule_id}_pct)."""
    prof = load_policy()["profiles"][profile]
    out = {}
    for r in prof["rules"]:
        th = r.get("threshold") or {}
        if "pct_of" in th:
            out[f"{r['rule_id']}_pct"] = th.get("pct")
    return out


def current_version(audit: list[dict[str, Any]]) -> int:
    return max((a.get("version") or 1 for a in audit), default=1)


def generate(case: str, run_dir: Path, out_dir: Path | None = None, version: int | None = None) -> dict[str, Any]:
    from .excel import build_workbook
    from .exceptions_report import build_exception_report
    from .icnote import build_ic_note

    out_dir = out_dir or (OUTPUTS / case)
    d = load_run(run_dir)
    version = version or current_version(d["audit"])
    from ..generate.excel import input_name
    from ..overrides import coerce

    effective = load_all_values(run_dir)
    eff = {(r.field_name, r.period): r for r in effective}
    xl_overrides = {}
    for k, o in d["overrides"].items():
        f, p = k.split("|", 1)
        rec = eff.get((f, p))
        xl_overrides[input_name(f, p)] = coerce(str(o["value"]), rec.value if rec else None)
    xlsx = out_dir / f"{case}_IPO_Working_v{version}.xlsx"
    parity = build_workbook(case, d["fields"], d["metrics"], d["tests"], d["summary"], d["exceptions"], d["audit"],
                            policy_params(), version, xlsx, xl_overrides)
    docx_path = out_dir / f"{case}_IC_Note_v{version}.docx"
    ic = build_ic_note(case, effective, d["metrics"], d["tests"], d["summary"], d["exceptions"], version, docx_path)
    exc_path = out_dir / f"{case}_Exception_Report_v{version}.md"
    build_exception_report(case, effective, d["metrics"], d["tests"], d["summary"], d["exceptions"], version,
                           exc_path)
    (run_dir / "parity_cells.json").write_text(json.dumps({k: {"cell": v["cell"], "python": str(v["python"])}
                                                           for k, v in parity.items()}, indent=0), encoding="utf-8")
    return {"xlsx": xlsx, "docx": docx_path, "exceptions": exc_path, "parity": parity, "ic": ic, "version": version}
