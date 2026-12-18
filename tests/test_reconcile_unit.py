"""Reconciliation rules on synthetic candidates (no case data needed)."""

from __future__ import annotations

from decimal import Decimal

from verinote.models import (
    Citation,
    ExceptionCategory,
    ExtractedFieldRecord,
    ExtractionMethod,
    SourceTier,
    ValidationStatus,
)
from verinote.reconcile import Reconciler, same_value, unit_ratio


def _c(value, raw, tier, doc="D1", conf="0.97", method=ExtractionMethod.TABLE, unit="INR_crore"):
    return ExtractedFieldRecord(
        field_name="revenue_from_operations", value=Decimal(value) if not isinstance(value, str) or value[0].isdigit()
        else value, unit=unit, period="FY2026", source_file=f"{doc}.pdf", page_or_section="p. 1",
        confidence=Decimal(conf), validation_status=ValidationStatus.VERIFIED, raw_value=raw, method=method,
        citation=Citation(doc_id=doc, source_file=f"{doc}.pdf", pdf_page=1, quote=raw), source_tier=SourceTier(tier))


def _resolve(*cands):
    r = Reconciler()
    return r.resolve_group("revenue_from_operations", "FY2026", list(cands)), r.exceptions


def test_printed_precision_equality():
    assert same_value(_c("665", "665", 1), _c("665.00", "665.00", 2))
    assert not same_value(_c("78.83", "78.83", 1), _c("78.81", "78.81", 2))
    # ₹ million 4,402.92 → ₹ crore 440.292; agrees with an ad's ₹ crore 440.29 at its printed precision
    assert same_value(_c("440.292", "4,402.92", 1), _c("440.29", "440.29", 2))


def test_agreeing_sources_corroborate_and_higher_tier_wins():
    best, exc = _resolve(_c("440.29", "440.29", 2, doc="AD"), _c("440.292", "4,402.92", 1, doc="RHP"))
    assert best.citation.doc_id == "RHP" and best.validation_status == ValidationStatus.CORROBORATED
    assert not exc


def test_disagreement_is_never_silently_resolved():
    best, exc = _resolve(_c("440.29", "440.29", 1, doc="RHP"), _c("450.10", "450.10", 2, doc="NSE"))
    assert best.validation_status == ValidationStatus.CONFLICT
    assert exc[0].category == ExceptionCategory.CONFLICTING_VALUES and len(exc[0].candidates) == 2


def test_unit_mismatch_detected():
    a, b = _c("440.29", "440.29", 1, doc="RHP"), _c("4402.9", "4,402.9", 2, doc="NSE")
    assert unit_ratio(a, b) == 10
    _, exc = _resolve(a, b)
    assert exc[0].category == ExceptionCategory.UNIT_MISMATCH and exc[0].blocks_conclusion


def test_low_confidence_ocr_is_not_evidence():
    best, exc = _resolve(_c("440.29", "440.29", 1, doc="RHP"),
                         _c("640.29", "640.29", 2, doc="AD", conf="0.6", method=ExtractionMethod.OCR))
    assert best.validation_status == ValidationStatus.VERIFIED and not exc
    assert "low-confidence" in best.note


def test_only_low_confidence_needs_review():
    best, exc = _resolve(_c("440.29", "440.29", 2, doc="AD", conf="0.6", method=ExtractionMethod.OCR))
    assert best.validation_status == ValidationStatus.NEEDS_REVIEW
    assert exc[0].category == ExceptionCategory.LOW_CONFIDENCE
