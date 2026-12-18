"""D19: only public thresholds are committed; internal ones come from a local file the loader prefers."""

from pathlib import Path

import yaml

from verinote import catalogue

PUBLIC = Path(catalogue.PUBLIC_POLICY)
# Brief's seven thresholds + public RBI regulatory limits. Nothing else may appear as a committed number.
ALLOWED_PUBLIC_NUMBERS = {2000, 3, 10, 1, 50, 5, 20}


def _numbers(node, out):
    if isinstance(node, dict):
        if set(node) == {"param"}:
            return
        for v in node.values():
            _numbers(v, out)
    elif isinstance(node, list):
        for v in node:
            _numbers(v, out)
    elif isinstance(node, (int, float)) and not isinstance(node, bool):
        out.add(node)


def test_committed_thresholds_are_public_only():
    raw = yaml.safe_load(PUBLIC.read_text())
    found: set = set()
    for prof in raw["profiles"].values():
        for rule in prof["rules"]:
            _numbers(rule.get("threshold", {}), found)
    assert found <= ALLOWED_PUBLIC_NUMBERS, found - ALLOWED_PUBLIC_NUMBERS


def test_internal_and_sme_rules_use_params():
    raw = yaml.safe_load(PUBLIC.read_text())
    main = {r["rule_id"]: r for r in raw["profiles"]["mainboard"]["rules"]}
    assert main["internal_limit_single_ipo"]["threshold"]["pct"] == {"param": "internal_single_ipo_pct_of_net_worth"}
    assert main["internal_limit_total_ipo"]["threshold"]["pct"] == {"param": "internal_total_ipo_pct_of_net_worth"}
    for rule in raw["profiles"]["sme"]["rules"]:
        if rule.get("inherit"):
            continue
        nums: set = set()
        _numbers(rule.get("threshold", {}), nums)
        assert not nums, (rule["rule_id"], nums)


def test_example_file_has_only_placeholders():
    ex = yaml.safe_load(Path(catalogue.INTERNAL_POLICY_EXAMPLE).read_text())
    vals: set = set()
    _numbers(ex["params"], vals)
    assert not vals


def test_loader_reports_missing_params_with_example(monkeypatch):
    monkeypatch.setenv("VERINOTE_INTERNAL_POLICY", str(catalogue.INTERNAL_POLICY_EXAMPLE))
    catalogue.load_policy.cache_clear()
    try:
        pol = catalogue.load_policy()
        assert pol["internal_params_source"] == "env"
        rules = {r["rule_id"]: r for r in pol["profiles"]["mainboard"]["rules"]}
        assert rules["internal_limit_total_ipo"]["missing_params"] == ["internal_total_ipo_pct_of_net_worth"]
        assert catalogue.NOT_CONFIGURED in rules["internal_limit_total_ipo"]["rule"]
        assert rules["mcap_min"]["missing_params"] == []  # public rules never depend on the local file
        sme = {r["rule_id"]: r for r in pol["profiles"]["sme"]["rules"]}
        assert sme["free_float_min"]["missing_params"] == ["sme.free_float_min_pct"]
        assert sme["rating_min"]["threshold"]["min_rating"] == "BBB-"  # inherited from mainboard
    finally:
        catalogue.load_policy.cache_clear()


def test_loader_prefers_local_file(monkeypatch, tmp_path):
    local = tmp_path / "internal_policy.yaml"
    local.write_text("params:\n  internal_total_ipo_pct_of_net_worth: 7\n")
    monkeypatch.delenv("VERINOTE_INTERNAL_POLICY", raising=False)
    monkeypatch.setattr(catalogue, "LOCAL_DIR", tmp_path)
    catalogue.load_policy.cache_clear()
    try:
        pol = catalogue.load_policy()
        assert pol["internal_params_source"] == "local"
        rule = next(r for r in pol["profiles"]["mainboard"]["rules"] if r["rule_id"] == "internal_limit_total_ipo")
        assert rule["threshold"]["pct"] == 7 and rule["missing_params"] == []
        assert "7% of net worth" in rule["rule"]
    finally:
        catalogue.load_policy.cache_clear()
