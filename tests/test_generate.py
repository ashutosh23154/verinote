"""M4: IPO Working parity, live overrides, IC note completeness and guardrail (synthetic issuer; no case data)."""

from __future__ import annotations

from decimal import Decimal

import openpyxl
import pytest

from tests.test_calc_policy_unit import issuer, rec
from verinote.calculate import Calculator
from verinote.generate.excel import build_workbook
from verinote.generate.icnote import Note, build_ic_note
from verinote.generate.parity import check_parity
from verinote.policy import PolicyEngine, overall_status


@pytest.fixture(scope="module")
def synthetic(tmp_path_factory):
    D = Decimal
    fields = issuer() + [rec("existing_holding_shares", D(0), "AS_OF"), rec("proposed_application_amount", D(600)),
                         rec("lot_size", D(21)), rec("max_bid_qty_qib", D(9_000_000)),
                         rec("oversubscription_scenarios", ["25", "50"]), rec("issuer_name", "Example Ltd"),
                         rec("allotment_date", "2026-10-21"), rec("issue_close_date", "2026-10-19")]
    metrics = Calculator(fields).run()
    tests = PolicyEngine(fields, metrics).run()
    summary = overall_status(tests)
    out = tmp_path_factory.mktemp("gen")
    xlsx = out / "w.xlsx"
    parity = build_workbook("example", fields, metrics, tests, summary, [], [], {}, 1, xlsx)
    return {"fields": fields, "metrics": metrics, "tests": tests, "summary": summary, "xlsx": xlsx,
            "parity": parity, "out": out}


def test_every_formula_matches_python(synthetic):
    res = check_parity(synthetic["xlsx"], synthetic["parity"])
    assert res["checked"] >= 40
    assert res["matched"] == res["checked"], res["mismatches"][:5]


def test_override_flows_through_live_formulas(synthetic, tmp_path):
    import formulas

    wb = openpyxl.load_workbook(synthetic["xlsx"])
    ws = wb["Inputs"]
    row = next(r for r in range(2, ws.max_row + 1) if ws.cell(r, 1).value == "price_band_lower")
    ws.cell(row, 6, value=600)  # reviewer override
    p = tmp_path / "overridden.xlsx"
    wb.save(p)
    sol = formulas.ExcelModel().loads(str(p)).finish().calculate()
    cell = synthetic["parity"]["market_cap_post_lower_band"]["cell"]
    got = next(v for k, v in sol.items() if k.upper().endswith(f"WORKING'!{cell}"))
    assert abs(Decimal(str(got.value[0][0])) - Decimal(57_282_100 * 600) / Decimal(10**7)) < Decimal("0.0001")


def test_workbook_layout_and_names(synthetic):
    wb = openpyxl.load_workbook(synthetic["xlsx"])
    assert {"Cover", "Working", "Inputs", "Policy", "Sources", "Exceptions", "Audit", "Scenarios"} <= set(wb.sheetnames)
    assert "post_issue_shares" in wb.defined_names and "market_cap_post_lower_band" in wb.defined_names
    hdr = [c.value for c in wb["Inputs"][1]]
    assert hdr[4:7] == ["Extracted", "Override", "Effective"]


def test_ic_note_complete_and_recommendation_blank(synthetic):
    res = build_ic_note("example", synthetic["fields"], synthetic["metrics"], synthetic["tests"], synthetic["summary"],
                        [], 1, synthetic["out"] / "n.docx")
    assert res["completeness"]["human_only_blank"] == 2
    secs = {s["section_id"]: s for s in res["sections"]}
    assert "does not recommend" in "".join(p.text for p in __import__("docx").Document(
        str(synthetic["out"] / "n.docx")).paragraphs)
    assert not secs["recommendation"]["narrative"]
    assert res["guardrail_flags"] == []


def test_guardrail_flags_an_unsupported_number(synthetic):
    n = Note(synthetic["fields"], synthetic["metrics"], synthetic["tests"], synthetic["summary"], [])
    s = n.section("valuation", "Valuation")
    n.para(f"Market cap is {n.met('market_cap_post|lower_band')} and growth was 37.5% last year.")
    assert any("37.5" in f for f in s.guardrail_flags)
    assert not any("3,809" in f for f in s.guardrail_flags)
