"""Core data objects.

The five records required by the brief keep its exact field names:
ExtractedFieldRecord, CalculatedMetricRecord, ComplianceTestRecord,
ICNoteSection and AuditEvent. Helper fields (quote, bbox, lineage, hash chain)
are added alongside them. DocumentRecord and ExceptionRecord cover Task 1
(provenance) and Task 3 (exception report).

Numbers are always ``Decimal``; nothing here is rounded. Rounding happens only
when rendering for display.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


def utcnow() -> datetime:
    return datetime.now(UTC)


# Value types a field can hold. Decimal first so numeric strings stay exact.
FieldValue = Decimal | int | date | str | list[str] | list[dict[str, Any]] | None


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


# ---------------------------------------------------------------- enums


class Confidentiality(str, Enum):
    PUBLIC = "public"
    INTERNAL = "internal"
    CONFIDENTIAL = "confidential"
    RESTRICTED = "restricted"  # e.g. licensed rating rationale: cite facts, never copy text


class DocType(str, Enum):
    RHP = "rhp"
    ANCHOR_FILING = "anchor_filing"
    EXCHANGE_FILING = "exchange_filing"  # NSE/BSE issue information, security parameters
    PRICE_BAND_AD = "price_band_ad"  # issuer advertisement
    RATING_RATIONALE = "rating_rationale"
    INVESTMENT_POLICY = "investment_policy"
    CME_SUMMARY = "cme_summary"
    PUBLIC_SNAPSHOT = "public_snapshot"  # Chittorgarh / InvestorGain etc.
    TEMPLATE = "template"  # sample outputs: format and logic only
    APPROVED_INPUT = "approved_input"  # reviewer-entered internal figure
    GOVERNANCE = "governance"


class SourceTier(int, Enum):
    """Source hierarchy (lower = more authoritative), from the governance documents."""

    RHP = 1
    OFFICIAL_FILING = 2  # exchange, issuer or lead-manager update
    ANCHOR_FILING = 3
    INVESTMENT_POLICY = 4
    APPROVED_SNAPSHOT = 5
    PREVIOUS_NOTES = 6  # format and logic reference only, never factual evidence


class ExtractionMethod(str, Enum):
    TABLE = "deterministic_table"
    TEXT_PATTERN = "deterministic_text"
    OCR = "ocr"
    LLM = "llm"  # always quote-verified before acceptance
    REVIEWER_INPUT = "reviewer_input"
    DERIVED = "derived"  # e.g. post-issue shares = pre-issue + fresh issue


class ValidationStatus(str, Enum):
    VERIFIED = "VERIFIED"  # quote found on page, unit known, checks passed
    CORROBORATED = "CORROBORATED"  # verified and agrees with another source
    NEEDS_REVIEW = "NEEDS_REVIEW"  # confidence below threshold or uncertain table
    CONFLICT = "CONFLICT"  # sources disagree; reviewer must choose
    MISSING = "MISSING"
    NOT_APPLICABLE = "NOT_APPLICABLE"  # e.g. fresh issue amount for a pure OFS
    OVERRIDDEN = "OVERRIDDEN"  # reviewer replaced the value with a reason


class Criticality(str, Enum):
    CRITICAL = "critical"
    NON_CRITICAL = "non_critical"


class MetricException(str, Enum):
    OK = "OK"
    MISSING_INPUT = "MISSING_INPUT"
    DIV_ZERO = "DIV_ZERO"
    NEG_DENOM = "NEG_DENOM"
    NON_COMPARABLE = "NON_COMPARABLE"  # mixed periods or bases
    PROVISIONAL = "PROVISIONAL"  # an input is in unresolved conflict or sample-derived


class ComplianceStatus(str, Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    CONDITIONAL = "CONDITIONAL"
    MANUAL_REVIEW = "MANUAL_REVIEW"


class OverallStatus(str, Enum):
    """Ordered from most to least severe; the overall status is the worst that applies."""

    BLOCKED_MANUAL_REVIEW = "BLOCKED_MANUAL_REVIEW"
    POLICY_BREACH = "POLICY_BREACH"
    CONDITIONAL = "CONDITIONAL"
    ALL_CHECKS_PASS = "ALL_CHECKS_PASS"


class ReviewerStatus(str, Enum):
    DRAFT = "DRAFT"
    IN_REVIEW = "IN_REVIEW"
    CHANGES_REQUESTED = "CHANGES_REQUESTED"
    APPROVED = "APPROVED"


class NarrativeOrigin(str, Enum):
    DETERMINISTIC = "deterministic_template"  # filled from verified facts by code
    AI_GENERATED = "ai_generated"  # labelled; numbers checked by the guardrail
    REVIEWER = "reviewer_written"


class ExceptionCategory(str, Enum):
    MISSING_FIELD = "MISSING_FIELD"
    CONFLICTING_VALUES = "CONFLICTING_VALUES"
    STALE_MARKET_DATA = "STALE_MARKET_DATA"
    UNSUPPORTED_CALCULATION = "UNSUPPORTED_CALCULATION"
    LOW_CONFIDENCE = "LOW_CONFIDENCE"
    POLICY_BREACH = "POLICY_BREACH"
    UNIT_MISMATCH = "UNIT_MISMATCH"
    UNVERIFIED_INPUT = "UNVERIFIED_INPUT"  # internal figure without an approved source
    ATTESTATION_PENDING = "ATTESTATION_PENDING"  # qualitative rule awaiting reviewer confirmation


class Severity(str, Enum):
    CRITICAL = "critical"
    NON_CRITICAL = "non_critical"


# ---------------------------------------------------------------- provenance


class DocumentRecord(_Model):
    """Task 1: one ingested file with its provenance."""

    doc_id: str
    file_name: str
    doc_type: DocType
    source_tier: SourceTier | None = None  # governance documents sit outside the hierarchy
    version_or_date: str | None = None
    source_owner: str
    confidentiality: Confidentiality
    checksum_sha256: str
    ingested_at: datetime = Field(default_factory=utcnow)
    retrieval_timestamp: datetime | None = None  # for changeable market data (snapshots)
    page_count: int | None = None
    printed_page_offset: int | None = None  # printed page = pdf page - offset (RHP: 5)
    ocr_used: bool = False
    redistribution_restricted: bool = False
    llm_allowed: bool = False  # only public documents may ever reach an external LLM

    @field_validator("checksum_sha256")
    @classmethod
    def _hex64(cls, v: str) -> str:
        if len(v) != 64 or any(c not in "0123456789abcdef" for c in v):
            raise ValueError("checksum_sha256 must be 64 lowercase hex characters")
        return v


class Citation(_Model):
    """Where a value came from. Printed page is what bankers cite; pdf_page drives click-to-source."""

    doc_id: str
    source_file: str
    pdf_page: int | None = None
    printed_page: str | None = None
    section: str | None = None
    quote: str | None = None  # verbatim span; for restricted docs keep to the minimal fact
    bbox: tuple[float, float, float, float] | None = None  # x0, y0, x1, y1 in PDF points

    def label(self) -> str:
        """Short inline citation such as 'RHP p. 89'."""
        page = self.printed_page or (str(self.pdf_page) if self.pdf_page else None)
        where = f"p. {page}" if page else (self.section or "")
        return f"{self.source_file} {where}".strip()


# ---------------------------------------------------------------- the five records


class ExtractedFieldRecord(_Model):
    # --- brief's fields
    field_name: str
    value: FieldValue = None
    unit: str | None = None  # canonical unit after normalisation, e.g. INR_crore, shares, INR_per_share
    period: str | None = None  # e.g. FY2026, Q1FY2027, AS_OF_2026-06-30, OFFER
    source_file: str | None = None
    page_or_section: str | None = None
    confidence: Decimal = Decimal(0)
    validation_status: ValidationStatus = ValidationStatus.MISSING
    # --- helpers
    record_id: str | None = None
    criticality: Criticality = Criticality.NON_CRITICAL
    raw_value: str | None = None  # exactly as printed, before normalisation
    raw_unit: str | None = None  # unit from the table caption, e.g. "in ₹ million"
    method: ExtractionMethod | None = None
    citation: Citation | None = None
    corroborations: list[Citation] = Field(default_factory=list)
    source_tier: SourceTier | None = None
    note: str | None = None

    @field_validator("confidence")
    @classmethod
    def _unit_interval(cls, v: Decimal) -> Decimal:
        if not Decimal(0) <= v <= Decimal(1):
            raise ValueError("confidence must be in [0, 1]")
        return v


class CalculatedMetricRecord(_Model):
    # --- brief's fields
    metric: str
    result: Decimal | None = None  # unrounded
    formula: str
    inputs: dict[str, Any] = Field(default_factory=dict)  # input name -> value used
    period: str | None = None
    unit: str | None = None
    exception_status: MetricException = MetricException.OK
    # --- helpers
    price_basis: str | None = None  # lower_band / upper_band / anchor_price / n.a.
    scenario: str | None = None  # e.g. oversubscription_25x
    lineage: dict[str, str] = Field(default_factory=dict)  # input name -> field record_id or metric id
    excel_formula: str | None = None  # the live formula written to the IPO Working
    display: str | None = None  # rounded text for humans, generated last


class ComplianceTestRecord(_Model):
    # --- brief's fields
    rule: str
    policy_clause: str  # exact clause reference, e.g. "Inv. Policy §vi 'Other limits' b.2, p. 40"
    threshold: str
    actual_value: str | None = None
    status: ComplianceStatus
    reviewer_note: str | None = None
    # --- helpers
    rule_id: str
    basis: str | None = None  # how actual_value was measured (definition, price point, source)
    inputs_used: dict[str, Any] = Field(default_factory=dict)
    input_flags: list[str] = Field(default_factory=list)  # e.g. SAMPLE_DERIVED, CONFLICT
    requires_attestation: bool = False
    attested_by: str | None = None
    attested_at: datetime | None = None
    evidence: list[Citation] = Field(default_factory=list)  # RHP pages a reviewer should read
    scenarios: dict[str, dict[str, str]] = Field(default_factory=dict)  # oversub tag -> {status, actual}


class ICNoteSection(_Model):
    # --- brief's fields
    section_name: str
    verified_facts: list[str] = Field(default_factory=list)  # ExtractedFieldRecord ids
    calculated_facts: list[str] = Field(default_factory=list)  # CalculatedMetricRecord ids
    narrative: str = ""
    sources: list[str] = Field(default_factory=list)  # inline citation labels used
    reviewer_status: ReviewerStatus = ReviewerStatus.DRAFT
    # --- helpers
    section_id: str
    narrative_origin: NarrativeOrigin = NarrativeOrigin.DETERMINISTIC
    guardrail_flags: list[str] = Field(default_factory=list)  # numbers in narrative without support
    populated: bool = False
    not_applicable_reason: str | None = None


class AuditEvent(_Model):
    """Append-only, hash-chained. hash = sha256(prev_hash + canonical JSON of the event body)."""

    # --- brief's fields
    actor: str  # user id or "system"
    action: str  # e.g. INGEST, EXTRACT, OVERRIDE, RESOLVE_CONFLICT, ATTEST, APPROVE, REGENERATE
    timestamp: datetime = Field(default_factory=utcnow)
    before_value: Any = None
    after_value: Any = None
    reason: str | None = None
    version: int
    # --- helpers
    target: str | None = None  # record id the action applies to
    source_file: str | None = None
    page_or_section: str | None = None
    prev_hash: str = "0" * 64
    hash: str | None = None

    def body(self) -> dict[str, Any]:
        data = self.model_dump(mode="json", exclude={"hash"})
        return data

    def compute_hash(self) -> str:
        canonical = json.dumps(self.body(), sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256((self.prev_hash + canonical).encode("utf-8")).hexdigest()

    def seal(self) -> AuditEvent:
        self.hash = self.compute_hash()
        return self


def verify_chain(events: list[AuditEvent]) -> bool:
    """True if every event's hash is correct and links to its predecessor."""
    prev = "0" * 64
    for ev in events:
        if ev.prev_hash != prev or ev.hash != ev.compute_hash():
            return False
        prev = ev.hash
    return True


# ---------------------------------------------------------------- exceptions


class Resolution(_Model):
    selected_value: FieldValue = None
    rationale: str
    source: str | None = None
    reviewer: str
    timestamp: datetime = Field(default_factory=utcnow)


class ExceptionRecord(_Model):
    exception_id: str
    category: ExceptionCategory
    severity: Severity
    subject: str  # field_name, metric or rule_id
    message: str
    candidates: list[dict[str, Any]] = Field(default_factory=list)  # competing values with citations
    blocks_conclusion: bool = False
    resolution: Resolution | None = None

    @property
    def open(self) -> bool:
        return self.resolution is None
