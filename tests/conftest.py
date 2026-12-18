"""Shared fixtures. Tests marked needs_data run only where the confidential case package is present locally."""

from __future__ import annotations

import pytest

from verinote.paths import case_root


def _has_data() -> bool:
    try:
        case_root()
        return True
    except (FileNotFoundError, OSError, RuntimeError, ValueError):
        return False


HAS_DATA = _has_data()


def pytest_collection_modifyitems(config, items):
    if HAS_DATA:
        return
    skip = pytest.mark.skip(reason="case package not present under data/ (confidential, never committed)")
    for item in items:
        if "needs_data" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(scope="session")
def tonbo_run(tmp_path_factory):
    """Ingest + parse the Tonbo package once per session into a temporary run folder."""
    from verinote.ingest import ingest
    from verinote.parse.run import load_candidates, parse_case

    run_dir = tmp_path_factory.mktemp("tonbo_run")
    docs = ingest("tonbo", run_dir)
    report = parse_case(run_dir)
    return {"dir": run_dir, "docs": docs, "report": report, "candidates": load_candidates(run_dir)}


@pytest.fixture(scope="session")
def tonbo_reconciled(tonbo_run):
    """Reconcile the session's parsed candidates (M2)."""
    from verinote.reconcile import Reconciler

    rec = Reconciler()
    resolved, supp = rec.run(tonbo_run["candidates"])
    by = {(r.field_name, r.period): r for r in resolved}
    return {"resolved": resolved, "supplementary": supp, "exceptions": rec.exceptions, "by": by}
