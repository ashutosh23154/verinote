"""VeriNote command line. Usage: ./verinote <command> [--case tonbo]

Commands: ingest, parse (incl. RHP extraction), reconcile, calc, policy, generate, run (all of these in order), eval,
attest <rule_id> --by NAME --reason TEXT (reviewer confirmation of a qualitative policy condition).
"""

from __future__ import annotations

import argparse
import sys
import time
from decimal import Decimal

from .ingest import ingest
from .paths import RUNS_DIR


def _ingest(case: str) -> None:
    t = time.perf_counter()
    docs = ingest(case, RUNS_DIR / case)
    by_conf: dict[str, int] = {}
    for d in docs:
        by_conf[d.confidentiality.value] = by_conf.get(d.confidentiality.value, 0) + 1
    print(f"ingest: {len(docs)} documents ({', '.join(f'{v} {k}' for k, v in sorted(by_conf.items()))}) "
          f"in {time.perf_counter() - t:.1f}s")


def _parse(case: str) -> None:
    from .parse.run import parse_case

    t = time.perf_counter()
    rep = parse_case(RUNS_DIR / case)
    print(f"parse: {rep['candidates']} source candidates from {len(rep['documents'])} documents "
          f"in {time.perf_counter() - t:.1f}s")
    for doc in rep["documents"].values():
        extra = []
        if doc.get("ocr_pages"):
            extra.append(f"OCR {len(doc['ocr_pages'])} pp, mean conf {doc['mean_ocr_conf']}")
        if "sections" in doc:
            extra.append(f"{doc['sections']} sections")
        if "clauses_found" in doc:
            extra.append(f"{doc['clauses_found']}/{doc['clauses_total']} policy clauses located")
        print(f"  {doc['file'][:48]:48} {doc.get('fields', 0):3} fields  {'; '.join(extra)}")
    for issue in rep["issues"]:
        print(f"  ! {issue}")


def _reconcile(case: str) -> None:
    from .parse.run import load_candidates
    from .reconcile import Reconciler, write_reconciled

    t = time.perf_counter()
    run_dir = RUNS_DIR / case
    rec = Reconciler()
    resolved, supp = rec.run(load_candidates(run_dir))
    write_reconciled(run_dir, resolved, supp, rec.exceptions)
    by: dict[str, int] = {}
    for r in resolved:
        by[r.validation_status.value] = by.get(r.validation_status.value, 0) + 1
    crit = sum(1 for e in rec.exceptions if e.blocks_conclusion)
    print(f"reconcile: {len(resolved)} field values ({', '.join(f'{v} {k}' for k, v in sorted(by.items()))}); "
          f"{len(rec.exceptions)} exceptions, {crit} blocking, in {time.perf_counter() - t:.1f}s")


def _calc(case: str) -> None:
    from .calculate import Calculator, write_metrics
    from .reconcile import load_all_values

    t = time.perf_counter()
    run_dir = RUNS_DIR / case
    recs = Calculator(load_all_values(run_dir)).run()
    write_metrics(run_dir, recs)
    by: dict[str, int] = {}
    for r in recs:
        by[r.exception_status.value] = by.get(r.exception_status.value, 0) + 1
    checks = [r for r in recs if r.inputs.get("_check")]
    failed = [r.metric for r in checks if r.result is not None and abs(r.result) > Decimal("0.05")]
    print(f"calc: {len(recs)} metric values ({', '.join(f'{v} {k}' for k, v in sorted(by.items()))}); "
          f"{len(checks)} identity checks, {len(failed)} failed{': ' + ', '.join(failed) if failed else ''}; "
          f"in {time.perf_counter() - t:.2f}s")


def _policy(case: str) -> None:
    import json

    from .calculate import load_metrics_jsonl
    from .policy import PolicyEngine, load_attestations, overall_status, write_policy
    from .reconcile import load_all_values

    run_dir = RUNS_DIR / case
    clauses = run_dir / "policy_clauses.json"
    tests = PolicyEngine(load_all_values(run_dir), load_metrics_jsonl(run_dir), attestations=load_attestations(run_dir),
                         clause_text=json.loads(clauses.read_text(encoding="utf-8")) if clauses.exists() else {}).run()
    summary = overall_status(tests)
    write_policy(run_dir, tests, summary)
    c = summary["counts"]
    print(f"policy: {len(tests)} tests ({c['PASS']} pass, {c['FAIL']} fail, {c['CONDITIONAL']} conditional, "
          f"{c['MANUAL_REVIEW']} manual review; attestations {summary['attestations']['given']} given, "
          f"{summary['attestations']['pending']} pending)")
    print(f"  overall: {summary['overall']} (if unblocked: {summary['status_if_unblocked']})")
    for r in summary["reasons"]:
        print(f"  - {r}")
    for tag, sc in summary.get("by_scenario", {}).items():
        print(f"  at {tag.replace('oversub_', '')} oversubscription: {sc['status_if_unblocked']} if unblocked"
              f" ({len(sc['changed'])} rule(s) change vs full allotment)")


def _attest(case: str, rule_id: str, by: str, reason: str) -> int:
    from .review import ReviewError, attest

    try:
        res = attest(case, rule_id, by, reason)
    except ReviewError as e:
        print(f"attest: {e}")
        return 2
    s = res["summary"]
    print(f"attest: {rule_id} confirmed by {by}; audit event appended; outputs regenerated as v{res['version']}")
    print(f"  overall: {s['overall']} (if unblocked: {s['status_if_unblocked']}); "
          f"attestations pending: {s['attestations']['pending']}")
    return 0

def _generate(case: str) -> None:
    import json

    from .generate.parity import check_parity
    from .generate.run import generate

    t = time.perf_counter()
    run_dir = RUNS_DIR / case
    res = generate(case, run_dir)
    par = check_parity(res["xlsx"], res["parity"])
    (run_dir / "parity.json").write_text(json.dumps(par, indent=1), encoding="utf-8")
    (run_dir / "ic_sections.json").write_text(json.dumps(res["ic"], indent=1, default=str), encoding="utf-8")
    c = res["ic"]["completeness"]
    print(f"generate (v{res['version']}) in {time.perf_counter() - t:.1f}s:")
    print(f"  IPO Working  {res['xlsx'].relative_to(res['xlsx'].parents[2])}  "
          f"Excel-vs-Python parity {par['matched']}/{par['checked']}")
    for m in par["mismatches"][:10]:
        print(f"    MISMATCH {m['metric']}: excel {m['excel']} python {m['python']}")
    print(f"  IC Note      {res['docx'].relative_to(res['docx'].parents[2])}  sections populated "
          f"{c['populated']}/{c['scored']} ({c['pct']}%), {c['human_only_blank']} left blank for the committee; "
          f"guardrail flags {len(res['ic']['guardrail_flags'])}")
    for f in res["ic"]["guardrail_flags"][:10]:
        print(f"    FLAG {f}")
    print(f"  Exceptions   {res['exceptions'].relative_to(res['exceptions'].parents[2])}")


def _eval(case: str) -> None:
    """Score against the local answer key (gitignored); writes runs/<case>/eval_fields.json, prints totals only."""
    import json

    from .evaluate import KEY_PATH, evaluate_fields
    from .reconcile import load_fields_jsonl

    if not KEY_PATH.exists():
        print(f"eval: no answer key at {KEY_PATH} (local only); skipped")
        return
    res = evaluate_fields(load_fields_jsonl(RUNS_DIR / case))
    (RUNS_DIR / case / "eval_fields.json").write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    print(f"eval ({res['summary']['label']}):")
    for k, v in res["summary"].items():
        if isinstance(v, dict):
            print(f"  {k:24s} {v['correct']}/{v['n']} = {v['pct']}%")
    print(f"  citation coverage        {res['summary']['citation_coverage_pct']}%")
    if (RUNS_DIR / case / "metrics.jsonl").exists():
        from .calculate import load_metrics_jsonl
        from .evaluate import evaluate_metrics

        mres = evaluate_metrics(load_metrics_jsonl(RUNS_DIR / case))
        (RUNS_DIR / case / "eval_metrics.json").write_text(json.dumps(mres, indent=1, default=str), encoding="utf-8")
        m, a = mres["metrics"], mres["abstain"]
        print(f"  metrics (hand-checked)   {m['correct']}/{m['n']} exact to 1e-6; unsourced inputs flagged "
              f"{a['correct']}/{a['n']}")
        for r in mres["rows"]:
            if not r["ok"]:
                print(f"    MISMATCH {r['metric']} [{r['basis']}]: {r['detail']}")
    par_p, ic_p = RUNS_DIR / case / "parity.json", RUNS_DIR / case / "ic_sections.json"
    if par_p.exists():
        par = json.loads(par_p.read_text(encoding="utf-8"))
        print(f"  Excel-vs-Python parity   {par['matched']}/{par['checked']} live formulas")
    if ic_p.exists():
        c = json.loads(ic_p.read_text(encoding="utf-8"))["completeness"]
        print(f"  IC note completeness     {c['populated']}/{c['scored']} = {c['pct']}% "
              f"(+{c['human_only_blank']} committee-only sections left blank)")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="verinote", description=__doc__.splitlines()[0])
    ap.add_argument("command", choices=["ingest", "parse", "reconcile", "calc", "policy", "generate", "eval", "attest", "review", "run"])
    ap.add_argument("rule_id", nargs="?", help="for attest: the attestation rule id")
    ap.add_argument("--case", default="tonbo")
    ap.add_argument("--by", help="for attest: reviewer name")
    ap.add_argument("--reason", help="for attest: evidence / reason")
    ap.add_argument("--demo", action="store_true", help="for review: mask internal bank figures")
    ap.add_argument("--port", type=int, default=8501, help="for review: port")
    args = ap.parse_args(argv)
    if args.command in ("ingest", "run"):
        _ingest(args.case)
    if args.command in ("parse", "run"):
        _parse(args.case)
    if args.command in ("reconcile", "run"):
        _reconcile(args.case)
    if args.command in ("calc", "run"):
        _calc(args.case)
    if args.command in ("policy", "run"):
        _policy(args.case)
    if args.command in ("generate", "run"):
        _generate(args.case)
    if args.command == "eval":
        _eval(args.case)
    if args.command == "review":
        import os
        import subprocess
        from pathlib import Path

        env = dict(os.environ, VERINOTE_CASE=args.case, VERINOTE_DEMO="1" if args.demo else "0")
        app = Path(__file__).parent / "ui" / "app.py"
        return subprocess.call([sys.executable, "-m", "streamlit", "run", str(app), "--server.port", str(args.port),
                                "--server.headless", "true", "--browser.gatherUsageStats", "false"], env=env)
    if args.command == "attest":
        return _attest(args.case, args.rule_id or "", args.by or "", args.reason or "")
    return 0


def cli() -> int:
    try:
        return main()
    except FileNotFoundError as e:
        print(f"verinote: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(cli())
