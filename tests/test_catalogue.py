from verinote.catalogue import load_fields, load_metrics, load_policy
from verinote.models import Criticality

IC_SECTIONS = {
    "header", "executive_summary", "company_profile", "promoter_background", "issue_details", "objects",
    "financial_analysis", "strengths", "risks", "valuation", "anchor_assessment", "limits", "proposal",
    "compliance", "regulatory_limits", "annexure",
}


def test_catalogue_loads_and_names_unique():
    cat = load_fields()
    assert len(cat.fields) >= 90
    assert len(cat.by_name()) == len(cat.fields)


def test_catalogue_has_no_values():
    # The catalogue describes fields; values come from documents. Only sample_ref may point at the sample.
    for f in load_fields().fields:
        dumped = f.model_dump()
        assert "value" not in dumped


def test_mandatory_fields_are_critical():
    by = load_fields().by_name()
    for name in ["issuer_name", "issue_type", "ofs_shares", "fresh_issue_shares", "price_band_lower",
                 "price_band_upper", "lot_size", "pre_issue_shares", "post_issue_shares", "pat",
                 "revenue_from_operations", "eps_diluted", "credit_rating_long_term", "anchor_allocations",
                 "bank_net_worth", "proposed_application_amount"]:
        assert by[name].criticality == Criticality.CRITICAL, name


def test_ic_sections_known():
    for f in load_fields().fields:
        assert set(f.ic_sections) <= IC_SECTIONS, (f.field_name, f.ic_sections)


def test_sme_profile_switches_fields():
    cat = load_fields()
    sme = {f.field_name for f in cat.for_profile("sme")}
    main = {f.field_name for f in cat.for_profile("mainboard")}
    assert "market_maker" in sme and "market_maker" not in main
    assert "anchor_allocations" in main and "anchor_allocations" not in sme


def test_metric_ids_unique():
    ids = [m["id"] for m in load_metrics()]
    assert len(ids) == len(set(ids))


def test_policy_rules_reference_known_clauses():
    pol = load_policy()
    clauses = pol["clauses"]
    for profile in pol["profiles"].values():
        for item in profile["rules"] + profile["attestations"]:
            if item.get("inherit") or item.get("clause") is None:
                continue
            assert item["clause"] in clauses, item["rule_id"]


def test_policy_pages_map_to_extract():
    pol = load_policy()
    for cid, c in pol["clauses"].items():
        assert c["printed_page"] in pol["page_map"], cid


def test_seven_mandatory_checks_present_for_mainboard():
    ids = {r["rule_id"] for r in load_policy()["profiles"]["mainboard"]["rules"]}
    assert {"rating_min", "mcap_min", "profitability", "free_float_min", "bank_holding_max",
            "industry_group_allotment_max", "stop_loss"} <= ids
    assert {"internal_limit_single_ipo", "internal_limit_total_ipo"} <= ids


def test_free_float_clause_is_exact():
    c = load_policy()["clauses"]["EQ-ML-OL-2"]
    assert (c["row"], c["bullet"], c["printed_page"]) == ("Other limits", 2, 40)


def test_team_decisions_encoded():
    s = load_policy()["settings"]
    assert s["rating_bank_facility_treatment"] in {"PASS_WITH_BASIS", "MANUAL_REVIEW"}
    assert s["limit_test_basis"] == "application_amount"
    attest = {a["rule_id"] for a in load_policy()["profiles"]["mainboard"]["attestations"]}
    assert "policy_version_confirmed" in attest
