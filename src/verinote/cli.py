"""VeriNote command line. Usage: ./verinote <command> [--case tonbo]

Commands available so far: ingest, parse, run (ingest + parse). Later milestones add extract, calc, policy,
generate and eval; `run` will chain all of them.
"""

from __future__ import annotations

import argparse
import sys
import time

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


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="verinote", description=__doc__.splitlines()[0])
    ap.add_argument("command", choices=["ingest", "parse", "run"])
    ap.add_argument("--case", default="tonbo")
    args = ap.parse_args(argv)
    if args.command in ("ingest", "run"):
        _ingest(args.case)
    if args.command in ("parse", "run"):
        _parse(args.case)
    return 0


if __name__ == "__main__":
    sys.exit(main())
