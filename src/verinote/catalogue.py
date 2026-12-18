"""Typed loaders for the YAML configuration (field catalogue, metrics, policy)."""

from __future__ import annotations

import os
import re
from functools import cache
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .models import Criticality, DocType
from .paths import CONFIG_DIR, LOCAL_DIR

Group = Literal[
    "issuer", "issue", "offer_structure", "shareholding", "financials", "ratios", "valuation_inputs",
    "peers", "anchor", "market", "rating", "risk", "legal", "internal",
]
DType = Literal["text", "int", "decimal", "date", "list", "table"]
Periods = Literal["offer", "restated", "as_of"]
Profile = Literal["mainboard", "sme"]


class SourceSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tier: int = Field(ge=1, le=6)
    doc_type: DocType
    section: str | None = None


class FieldSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    field_name: str
    group: Group
    dtype: DType
    unit: str | None = None
    periods: Periods
    criticality: Criticality
    profiles: list[Profile]
    sources: list[SourceSpec]
    sample_ref: dict[str, Any] | None = None
    ic_sections: list[str] = Field(default_factory=list)

    @field_validator("sources")
    @classmethod
    def _ordered_by_tier(cls, v: list[SourceSpec]) -> list[SourceSpec]:
        if not v:
            raise ValueError("every field needs at least one source")
        tiers = [s.tier for s in v]
        if tiers != sorted(tiers):
            raise ValueError(f"sources must be ordered by the source hierarchy, got tiers {tiers}")
        if any(s.tier == 6 for s in v):
            raise ValueError("previous notes (tier 6) are never a factual source")
        return v


class FieldCatalogue(BaseModel):
    version: str
    fields: list[FieldSpec]

    def by_name(self) -> dict[str, FieldSpec]:
        return {f.field_name: f for f in self.fields}

    def for_profile(self, profile: Profile) -> list[FieldSpec]:
        return [f for f in self.fields if profile in f.profiles]


def _load_yaml(path: Path) -> Any:
    with path.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)


@cache
def load_fields(path: Path | None = None) -> FieldCatalogue:
    cat = FieldCatalogue.model_validate(_load_yaml(path or CONFIG_DIR / "fields.yaml"))
    names = [f.field_name for f in cat.fields]
    dupes = {n for n in names if names.count(n) > 1}
    if dupes:
        raise ValueError(f"duplicate field names in catalogue: {sorted(dupes)}")
    return cat


@cache
def load_metrics(path: Path | None = None) -> list[dict[str, Any]]:
    return _load_yaml(path or CONFIG_DIR / "metrics.yaml")["metrics"]


# ---------------------------------------------------------------- policy (public rules + local internal params)

PUBLIC_POLICY = CONFIG_DIR / "policy" / "investment_policy.yaml"
INTERNAL_POLICY_EXAMPLE = CONFIG_DIR / "policy" / "internal_policy.example.yaml"
NOT_CONFIGURED = "[internal parameter not configured]"
_PLACEHOLDER = re.compile(r"\{([a-z_][a-z0-9_.]*)\}")


def internal_policy_path() -> tuple[Path, str]:
    """Where internal parameters come from: $VERINOTE_INTERNAL_POLICY, else data/local, else the example."""
    env = os.environ.get("VERINOTE_INTERNAL_POLICY")
    if env:
        return Path(env), "env"
    local = LOCAL_DIR / "internal_policy.yaml"
    if local.exists():
        return local, "local"
    return INTERNAL_POLICY_EXAMPLE, "example"


def _lookup(params: dict[str, Any], dotted: str) -> Any:
    node: Any = params
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


def _fmt(v: Any) -> str:
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def _resolve(obj: Any, params: dict[str, Any], missing: set[str]) -> Any:
    """Replace {param: name} nodes with values; record names whose value is null or absent."""
    if isinstance(obj, dict):
        if set(obj) == {"param"}:
            val = _lookup(params, obj["param"])
            if val is None:
                missing.add(obj["param"])
            return val
        return {k: _resolve(v, params, missing) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_resolve(v, params, missing) for v in obj]
    if isinstance(obj, str):
        def sub(m: re.Match[str]) -> str:
            val = _lookup(params, m.group(1))
            if val is None:
                missing.add(m.group(1))
                return NOT_CONFIGURED
            return _fmt(val)
        return _PLACEHOLDER.sub(sub, obj)
    return obj


def _merge_inherited(items: list[dict[str, Any]], parent: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_id = {i["rule_id"]: i for i in parent}
    out = []
    for item in items:
        if item.get("inherit"):
            base = dict(by_id[item["rule_id"]])
            base.update({k: v for k, v in item.items() if k != "inherit"})
            out.append(base)
        else:
            out.append(item)
    return out


@cache
def load_policy(path: Path | None = None) -> dict[str, Any]:
    """Public policy rules with internal parameters filled in from the local file (preferred) or the example.

    Each rule and attestation gets `missing_params`: internal parameters it needs that are not configured.
    The engine reports such rules as MANUAL_REVIEW.
    """
    pol = _load_yaml(path or PUBLIC_POLICY)
    ipath, isource = internal_policy_path()
    internal = _load_yaml(ipath) or {}
    params = internal.get("params") or {}
    main = pol["profiles"]["mainboard"]
    for name, prof in pol["profiles"].items():
        if name != "mainboard":
            prof["rules"] = _merge_inherited(prof["rules"], main["rules"])
            prof["attestations"] = _merge_inherited(prof["attestations"], main["attestations"])
    for prof in pol["profiles"].values():
        for key in ("rules", "attestations"):
            resolved = []
            for item in prof[key]:
                missing: set[str] = set()
                r = _resolve(item, params, missing)
                r["missing_params"] = sorted(missing)
                resolved.append(r)
            prof[key] = resolved
    pol["internal_params_source"] = isource
    pol["internal_policy_version"] = internal.get("version")
    return pol
