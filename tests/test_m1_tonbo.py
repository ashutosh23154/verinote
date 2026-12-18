"""M1 acceptance tests on the real Tonbo package (skipped where data/ is absent).

Only public facts are asserted as literals. Internal figures (CME) are compared against the local approved-inputs
file, never hardcoded, so nothing internal enters the repo.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal

import pytest

from verinote.models import Confidentiality, DocType, ExtractionMethod

pytestmark = pytest.mark.needs_data


def _field(cands, name, doc_type=None, file_kw=None):
    hits = [c for c in cands if c.field_name == name
            and (doc_type is None or c.citation.doc_id.startswith(doc_type.upper()))
            and (file_kw is None or file_kw in c.source_file)]
    assert hits, f"{name} not extracted"
    return hits[0]


# ------------------------------------------------------------------ ingest


def test_manifest_classifies_every_document(tonbo_run):
    docs = {d.doc_type: d for d in tonbo_run["docs"]}
    assert len(tonbo_run["docs"]) == 15
    assert docs[DocType.RHP].page_count == 554 and docs[DocType.RHP].source_tier == 1
    assert docs[DocType.INVESTMENT_POLICY].confidentiality == Confidentiality.CONFIDENTIAL
    assert docs[DocType.CME_SUMMARY].confidentiality == Confidentiality.CONFIDENTIAL
    assert docs[DocType.RATING_RATIONALE].redistribution_restricted
    # Only public documents may ever reach an external LLM.
    assert all(not d.llm_allowed for d in tonbo_run["docs"] if d.confidentiality != Confidentiality.PUBLIC)
    nse = next(d for d in tonbo_run["docs"] if "Issue Information" in d.file_name)
    assert nse.retrieval_timestamp.isoformat() == "2026-10-15T12:25:00+05:30"
    assert all(len(d.checksum_sha256) == 64 for d in tonbo_run["docs"])


def test_changed_original_is_refused(tonbo_run, tmp_path):
    from verinote.ingest import ingest

    manifest = json.loads((tonbo_run["dir"] / "manifest.json").read_text())
    manifest["documents"][0]["checksum_sha256"] = "0" * 64
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(RuntimeError, match="checksum mismatch"):
        ingest("tonbo", tmp_path)


def test_audit_chain_records_ingestion(tonbo_run):
    from verinote.audit import AuditLog

    log = AuditLog(tonbo_run["dir"] / "audit.jsonl")
    assert log.verify()
    assert sum(1 for e in log.events() if e.action == "INGEST") == 15


# ------------------------------------------------------------------ RHP structure


EXPECTED_SECTIONS = {  # key: printed start page, from the RHP's own table of contents
    "risk_factors": 21, "the_offer": 84, "summary_financials": 86, "general_information": 96,
    "capital_structure": 106, "objects": 134, "basis_for_offer_price": 138, "industry_overview": 160,
    "our_business": 245, "our_management": 300, "our_promoters": 318, "restated_financials": 322,
    "mdna": 405, "outstanding_litigation": 447, "offer_structure": 478,
}


def test_rhp_printed_page_offset(tonbo_run):
    rhp = next(v for v in tonbo_run["report"]["documents"].values() if "RHP" in v["file"])
    assert rhp["printed_offset"] == 5


def test_rhp_section_map(tonbo_run):
    sections = json.loads((tonbo_run["dir"] / "sections.json").read_text())
    for key, printed in EXPECTED_SECTIONS.items():
        assert key in sections, key
        assert sections[key]["start_printed"] == str(printed), key
        assert sections[key]["start_pdf"] == printed + 5, key
        assert sections[key]["verified"], key
    assert not tonbo_run["report"]["issues"]


# ------------------------------------------------------------------ anchor letter


def test_anchor_table_reconciles(tonbo_run):
    anchor = next(v for v in tonbo_run["report"]["documents"].values() if v["file"].startswith("Anchor"))
    chk = anchor["checks"]
    assert chk["rows"] == 43
    assert chk["sum_shares"] == 3_648_013 == chk["totals"]["all"]["shares"]
    assert Decimal(chk["sum_amount_inr"]) == Decimal("2553609100.00")  # ₹255.36 crore
    assert chk["row_amount_mismatches"] == []
    assert chk["sub_table_sums"]["mutual_fund"] == chk["totals"]["mutual_fund"]["shares"] == 2_105_565
    assert chk["sub_table_sums"]["insurance"] == chk["totals"]["insurance"]["shares"] == 285_810


def test_anchor_rows_categorised_from_issuer_sub_tables(tonbo_run):
    rows = _field(tonbo_run["candidates"], "anchor_allocations").value
    by_cat: dict[str, int] = {}
    for r in rows:
        by_cat[r["category"]] = by_cat.get(r["category"], 0) + r["shares"]
    assert by_cat["mutual_fund"] == 2_105_565 and by_cat["insurance"] == 285_810
    assert sum(by_cat.values()) == 3_648_013


def test_anchor_headline_fields(tonbo_run):
    c = tonbo_run["candidates"]
    assert _field(c, "anchor_total_shares").value == 3_648_013
    assert _field(c, "anchor_allocation_price").value == Decimal("700.00")
    assert _field(c, "anchor_allocation_price").citation.quote


# ------------------------------------------------------------------ exchange pages


def test_nse_snapshot_fields(tonbo_run):
    c = tonbo_run["candidates"]
    f = lambda n: _field(c, n, file_kw="Issue Information").value
    assert f("price_band_lower") == 665 and f("price_band_upper") == 700
    assert f("ofs_shares") == 12_174_046 and f("face_value") == 2 and f("lot_size") == 21
    assert f("issue_open_date") == date(2026, 10, 15) and f("issue_close_date") == date(2026, 10, 19)
    assert f("employee_discount") == 65 and f("shares_employee_reservation") == 14_000
    assert f("max_bid_qty_qib") == 8_512_014
    assert "2026-10-15T12:25" in _field(c, "ofs_shares", file_kw="Issue Information").note


def test_post_anchor_category_split_adds_up(tonbo_run):
    c = tonbo_run["candidates"]
    f = lambda n: _field(c, n, file_kw="POSTANCHOR").value
    parts = [f("shares_anchor"), f("shares_qib_net"), f("shares_nib_above_10l"), f("shares_nib_2l_to_10l"),
             f("shares_retail"), f("shares_employee_reservation")]
    assert parts == [3_648_013, 2_432_009, 1_216_005, 608_002, 4_256_017, 14_000]
    assert sum(parts) == f("ofs_shares") == 12_174_046


# ------------------------------------------------------------------ price-band ads (OCR)


@pytest.mark.parametrize("paper", ["FE_", "Jansatta"])
def test_ad_offer_table_resolved_by_in_document_arithmetic(tonbo_run, paper):
    c = tonbo_run["candidates"]
    shares = _field(c, "post_issue_shares", file_kw=paper)
    lo = _field(c, "market_cap_reported_lower", file_kw=paper)
    hi = _field(c, "market_cap_reported_upper", file_kw=paper)
    assert shares.value == 57_282_100
    assert lo.raw_value == "38092.60" and lo.value == Decimal("3809.260") and lo.unit == "INR_crore"
    assert hi.raw_value == "40097.47"
    assert shares.method == ExtractionMethod.OCR and shares.confidence >= Decimal("0.9")


@pytest.mark.parametrize("paper", ["FE_", "Jansatta"])
def test_ad_headline_fields(tonbo_run, paper):
    c = tonbo_run["candidates"]
    f = lambda n: _field(c, n, file_kw=paper).value
    assert f("price_band_lower") == Decimal("665.00") and f("price_band_upper") == Decimal("700.00")
    assert f("issuer_pe_reported_upper") == Decimal("78.83") and f("issuer_pe_reported_lower") == Decimal("74.89")
    assert f("anchor_bid_date") == date(2026, 10, 14)


# ------------------------------------------------------------------ rating (facts only) and CME


def test_rating_facts(tonbo_run):
    c = tonbo_run["candidates"]
    assert _field(c, "credit_rating_long_term").value == "Crisil BBB+"
    assert _field(c, "credit_rating_outlook").value == "Stable"
    assert _field(c, "credit_rating_instrument").value == "Bank loan facilities"
    assert _field(c, "credit_rating_date").value == date(2026, 8, 14)


def test_cme_matches_local_approved_input(tonbo_run):
    from verinote.inputs import load_approved_inputs

    cme = _field(tonbo_run["candidates"], "cme_outstanding")
    assert cme.unit == "INR_crore" and cme.citation.section.startswith("slide")
    approved = load_approved_inputs().inputs
    if approved.get("cme_outstanding") is None or approved["cme_outstanding"].value is None:
        pytest.skip("no local approved CME figure to compare against")
    assert Decimal(str(cme.value)) == Decimal(str(approved["cme_outstanding"].value))


# ------------------------------------------------------------------ policy extract (OCR)


def test_policy_pages_keep_printed_numbers(tonbo_run):
    pol = next(v for v in tonbo_run["report"]["documents"].values() if "Equity_Investments" in v["file"])
    assert pol["clauses_found"] == pol["clauses_total"]


def test_free_float_clause_recovered(tonbo_run):
    clauses = json.loads((tonbo_run["dir"] / "policy_clauses.json").read_text())
    ff = clauses["EQ-ML-OL-2"]
    assert ff["printed_page"] == 40 and ff["pdf_page"] == 5
    text = ff["text"].lower()
    assert "10% free float" in text and "promoter" in text and "lock in" in text
