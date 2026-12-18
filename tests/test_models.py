from datetime import UTC, datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError

from verinote.models import (
    AuditEvent,
    CalculatedMetricRecord,
    Citation,
    ComplianceStatus,
    ComplianceTestRecord,
    Confidentiality,
    DocType,
    DocumentRecord,
    ExtractedFieldRecord,
    ICNoteSection,
    SourceTier,
    verify_chain,
)

# The brief's required components, by record (field names must match exactly).
BRIEF_FIELDS = {
    ExtractedFieldRecord: ["field_name", "value", "unit", "period", "source_file", "page_or_section",
                           "confidence", "validation_status"],
    CalculatedMetricRecord: ["metric", "result", "formula", "inputs", "period", "unit", "exception_status"],
    ComplianceTestRecord: ["rule", "policy_clause", "threshold", "actual_value", "status", "reviewer_note"],
    ICNoteSection: ["section_name", "verified_facts", "calculated_facts", "narrative", "sources", "reviewer_status"],
    AuditEvent: ["actor", "action", "timestamp", "before_value", "after_value", "reason", "version"],
}


@pytest.mark.parametrize("model,names", BRIEF_FIELDS.items(), ids=lambda x: getattr(x, "__name__", ""))
def test_brief_field_names_present(model, names):
    assert set(names) <= set(model.model_fields)


def test_extracted_field_keeps_decimal_exactly():
    rec = ExtractedFieldRecord(field_name="pat", value=Decimal("508.80"), unit="INR_crore", confidence=Decimal("0.9"))
    assert rec.value == Decimal("508.80") and isinstance(rec.value, Decimal)


@pytest.mark.parametrize("bad", [Decimal("-0.01"), Decimal("1.01")])
def test_confidence_bounded(bad):
    with pytest.raises(ValidationError):
        ExtractedFieldRecord(field_name="x", confidence=bad)


def test_unknown_fields_rejected():
    with pytest.raises(ValidationError):
        ExtractedFieldRecord(field_name="x", surprise=1)


def test_document_checksum_validated():
    good = {"doc_id": "d1", "file_name": "rhp.pdf", "doc_type": DocType.RHP, "source_tier": SourceTier.RHP,
            "source_owner": "Issuer", "confidentiality": Confidentiality.PUBLIC, "checksum_sha256": "a" * 64}
    assert DocumentRecord(**good).llm_allowed is False  # default: nothing goes to an LLM unless allowed
    with pytest.raises(ValidationError):
        DocumentRecord(**{**good, "checksum_sha256": "XYZ"})


def test_citation_label_prefers_printed_page():
    c = Citation(doc_id="d1", source_file="RHP", pdf_page=94, printed_page="89")
    assert c.label() == "RHP p. 89"


def test_compliance_record_minimal():
    r = ComplianceTestRecord(rule_id="mcap_min", rule="Market cap ≥ ₹2,000 cr", policy_clause="EQ-ML-MCAP",
                             threshold="2000", status=ComplianceStatus.PASS)
    assert r.requires_attestation is False


def _chain(n: int) -> list[AuditEvent]:
    events, prev = [], "0" * 64
    for i in range(n):
        ev = AuditEvent(actor="analyst1", action="OVERRIDE", version=i + 1, target=f"f{i}",
                        before_value="1", after_value="2", reason="typo in table",
                        timestamp=datetime(2026, 12, 18, tzinfo=UTC), prev_hash=prev).seal()
        events.append(ev)
        prev = ev.hash
    return events


def test_audit_chain_verifies():
    assert verify_chain(_chain(5))


def test_audit_chain_detects_tampering():
    events = _chain(5)
    events[2].after_value = "999"  # edit history after the fact
    assert not verify_chain(events)


def test_audit_chain_detects_deletion():
    events = _chain(5)
    del events[1]
    assert not verify_chain(events)
