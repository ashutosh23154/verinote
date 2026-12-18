from verinote.inputs import InputProvenance, load_approved_inputs

YAML = """
case_id: demo
inputs:
  bank_net_worth:            {value: 1000, unit: INR_crore, source: approved_internal, approved_by: cfo}
  cme_outstanding:           {value: 50, unit: INR_crore, source: cme_summary}
  existing_ipo_exposure_mainboard: {value: 40, unit: INR_crore, source: sample_output}
  existing_industry_group_allotment: {value: 12.5, unit: INR_crore, source: reviewer_estimate, owner: analyst1}
  existing_holding_shares:   {value: null, unit: shares}
  grey_market_premium:       {value: 10, unit: INR, source: sample_output, caveat: "not for reliance"}
"""


def _load(tmp_path):
    p = tmp_path / "approved_inputs.yaml"
    p.write_text(YAML)
    return load_approved_inputs(p)


def test_provenance_tags(tmp_path):
    ai = _load(tmp_path)
    assert ai.get("bank_net_worth").provenance == InputProvenance.APPROVED_INTERNAL
    assert ai.get("cme_outstanding").provenance == InputProvenance.CME_SUMMARY
    assert ai.get("existing_ipo_exposure_mainboard").provenance == InputProvenance.SAMPLE_DERIVED
    assert ai.get("existing_industry_group_allotment").provenance == InputProvenance.REVIEWER_ESTIMATE
    assert ai.get("existing_holding_shares").provenance == InputProvenance.MISSING
    assert ai.get("not_listed_at_all").provenance == InputProvenance.MISSING


def test_gmp_is_always_unverified(tmp_path):
    assert _load(tmp_path).get("grey_market_premium").provenance == InputProvenance.UNVERIFIED_MARKET


def test_only_approved_authoritative_inputs_support_clean_pass(tmp_path):
    ai = _load(tmp_path)
    assert ai.get("bank_net_worth").supports_clean_pass
    assert not ai.get("cme_outstanding").supports_clean_pass  # authoritative but not yet approved
    assert not ai.get("existing_industry_group_allotment").supports_clean_pass
    assert ai.get("existing_industry_group_allotment").flags == ["REVIEWER_ESTIMATE", "UNAPPROVED"]
    assert ai.get("existing_ipo_exposure_mainboard").flags == ["SAMPLE_DERIVED", "UNAPPROVED"]
