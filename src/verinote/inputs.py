"""Approved internal inputs: figures that have no source in the public package.

Loaded from data/local/approved_inputs.yaml (gitignored; template in config/approved_inputs.example.yaml).
Every input carries a provenance tag. Only APPROVED_INTERNAL and CME_SUMMARY inputs that a named person has
approved can support ALL_CHECKS_PASS; SAMPLE_DERIVED and REVIEWER_ESTIMATE inputs still let a rule compute a
status, but the status is labelled and the overall conclusion cannot be a clean pass.
"""

from __future__ import annotations

import os
from datetime import date, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field

from .paths import CONFIG_DIR, LOCAL_DIR


class InputProvenance(StrEnum):
    APPROVED_INTERNAL = "APPROVED_INTERNAL"  # from an authorised internal system / document
    CME_SUMMARY = "CME_SUMMARY"  # from the Capital Market Exposure summary in the package
    SAMPLE_DERIVED = "SAMPLE_DERIVED"  # found only in the sample outputs (format reference, not evidence)
    REVIEWER_ESTIMATE = "REVIEWER_ESTIMATE"  # entered by a reviewer as an estimate
    UNVERIFIED_MARKET = "UNVERIFIED_MARKET"  # unofficial market indicator (e.g. GMP), never feeds a policy check
    MISSING = "MISSING"


_SOURCE_MAP = {
    "approved_internal": InputProvenance.APPROVED_INTERNAL,
    "cme_summary": InputProvenance.CME_SUMMARY,
    "sample_output": InputProvenance.SAMPLE_DERIVED,
    "reviewer_estimate": InputProvenance.REVIEWER_ESTIMATE,
    "unverified_market": InputProvenance.UNVERIFIED_MARKET,
}
_MARKET_INDICATORS = {"grey_market_premium"}


class ApprovedInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    value: Any = None
    unit: str | None = None
    as_of: date | None = None
    source: str | None = None
    owner: str | None = None
    approved_by: str | None = None
    note: str | None = None
    retrieved_at: datetime | None = None
    url: str | None = None
    caveat: str | None = None

    @property
    def provenance(self) -> InputProvenance:
        if self.value is None:
            return InputProvenance.MISSING
        if self.name in _MARKET_INDICATORS:
            return InputProvenance.UNVERIFIED_MARKET
        if self.source is None:
            return InputProvenance.REVIEWER_ESTIMATE
        return _SOURCE_MAP.get(self.source, InputProvenance.REVIEWER_ESTIMATE)

    @property
    def supports_clean_pass(self) -> bool:
        """True only for approved, authoritative inputs."""
        return self.provenance in {InputProvenance.APPROVED_INTERNAL, InputProvenance.CME_SUMMARY} and bool(
            self.approved_by
        )

    @property
    def flags(self) -> list[str]:
        """Labels shown next to any check that uses this input."""
        out = [] if self.provenance in {InputProvenance.APPROVED_INTERNAL, InputProvenance.CME_SUMMARY} else [
            self.provenance.value
        ]
        if self.value is not None and not self.approved_by:
            out.append("UNAPPROVED")
        return out


class ApprovedInputs(BaseModel):
    case_id: str | None = None
    as_of: date | None = None
    inputs: dict[str, ApprovedInput] = Field(default_factory=dict)
    portfolio: list[dict[str, Any]] = Field(default_factory=list)
    source_file: str | None = None

    def get(self, name: str) -> ApprovedInput:
        return self.inputs.get(name) or ApprovedInput(name=name)


def approved_inputs_path() -> Path:
    env = os.environ.get("VERINOTE_APPROVED_INPUTS")
    if env:
        return Path(env)
    local = LOCAL_DIR / "approved_inputs.yaml"
    return local if local.exists() else CONFIG_DIR / "approved_inputs.example.yaml"


def load_approved_inputs(path: Path | None = None) -> ApprovedInputs:
    p = path or approved_inputs_path()
    raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    inputs = {k: ApprovedInput(name=k, **(v or {})) for k, v in (raw.get("inputs") or {}).items()}
    return ApprovedInputs(case_id=raw.get("case_id"), as_of=raw.get("as_of"), inputs=inputs,
                          portfolio=raw.get("portfolio") or [], source_file=str(p))
