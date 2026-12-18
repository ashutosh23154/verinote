"""Task 2/3 core: reconcile candidates from every source into one record per (field, period).

Rules (CLAUDE.md §6.4 and DECISIONS):
- Source hierarchy: lower tier number wins (RHP 1 > exchange/ad 2 > anchor 3 > policy/approved inputs 4 > ...).
  Within a tier, deterministic text/table beats OCR, then higher confidence.
- Values are compared within the precision they were printed with (half a unit in the last printed decimal),
  so 665 and 665.00 agree, and 78.83 vs 78.81 do not.
- Disagreement between reliable candidates (confidence ≥ 0.85) is never silently resolved: the record is marked
  CONFLICT and an exception lists every candidate with its citation for the reviewer to choose, with a reason.
- A ×10 / ×100 / ×1,000 / lakh / crore ratio between candidates is reported as UNIT_MISMATCH.
- A low-confidence candidate that disagrees with a reliable one is kept for display but is not evidence.
- Catalogue fields with no candidate are MISSING; critical ones block the overall conclusion.
- Internal figures come only from the approved-inputs file, tagged with their provenance (D5, D19, D23).
"""

from __future__ import annotations

import datetime as dt
import json
import re
from collections import defaultdict
from decimal import Decimal
from pathlib import Path
from typing import Any

from .catalogue import FieldSpec, load_fields
from .inputs import InputProvenance, load_approved_inputs
from .models import (
    Citation,
    Criticality,
    ExceptionCategory,
    ExceptionRecord,
    ExtractedFieldRecord,
    ExtractionMethod,
    Severity,
    SourceTier,
    ValidationStatus,
)
from .parse.numbers import parse_number

REVIEW_THRESHOLD = Decimal("0.85")
UNIT_RATIOS = [Decimal(10) ** k for k in (1, 2, 3, 5, 7)]
_METHOD_RANK = {ExtractionMethod.TABLE: 0, ExtractionMethod.TEXT_PATTERN: 0, ExtractionMethod.DERIVED: 1,
                ExtractionMethod.REVIEWER_INPUT: 1, ExtractionMethod.OCR: 2, ExtractionMethod.LLM: 3}


# ---------------------------------------------------------------- comparison


def _decimals(raw: str | None) -> int | None:
    if raw is None:
        return None
    m = re.search(r"\d(?:[\d,]*)(?:\.(\d+))?", raw)
    if not m:
        return None
    return len(m.group(1)) if m.group(1) else 0


def _half_ulp(rec: ExtractedFieldRecord) -> Decimal:
    """Half a unit in the last printed decimal, expressed in the record's canonical unit."""
    v = rec.value
    if not isinstance(v, (Decimal, int)):
        return Decimal(0)
    raws = [r.strip() for r in (rec.raw_value or "").split("+")]
    d = min((x for x in (_decimals(r) for r in raws) if x is not None), default=None)
    if d is None:
        return Decimal(0)
    raw_num = parse_number(raws[0].rstrip("*#")) if len(raws) == 1 else None
    scale = Decimal(1)
    if raw_num not in (None, Decimal(0)) and Decimal(v) != 0:
        scale = abs(Decimal(v) / raw_num)
    return (Decimal(1) / (Decimal(10) ** d)) * scale / 2


def _norm_text(s: Any) -> str:
    s = str(s).lower()
    s = re.sub(r"\(formerly[^)]*\)", "", s)
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def same_value(a: ExtractedFieldRecord, b: ExtractedFieldRecord) -> bool:
    va, vb = a.value, b.value
    if isinstance(va, (Decimal, int)) and isinstance(vb, (Decimal, int)):
        tol = max(_half_ulp(a), _half_ulp(b))
        return abs(Decimal(va) - Decimal(vb)) <= tol
    if isinstance(va, dt.date) or isinstance(vb, dt.date):
        return str(va) == str(vb)
    if isinstance(va, list) and isinstance(vb, list):
        if va and isinstance(va[0], dict) or vb and isinstance(vb[0], dict):
            return True  # tables are compared by dedicated checks, not here
        ta, tb = " ".join(map(_norm_text, va)), " ".join(map(_norm_text, vb))
        return all(_norm_text(x) in tb for x in va) or all(_norm_text(x) in ta for x in vb)
    na, nb = _norm_text(va), _norm_text(vb)
    return bool(na) and (na == nb or na in nb or nb in na)


def unit_ratio(a: ExtractedFieldRecord, b: ExtractedFieldRecord) -> Decimal | None:
    va, vb = a.value, b.value
    if not (isinstance(va, (Decimal, int)) and isinstance(vb, (Decimal, int))) or not va or not vb:
        return None
    big, small = max(abs(Decimal(va)), abs(Decimal(vb))), min(abs(Decimal(va)), abs(Decimal(vb)))
    r = big / small
    for u in UNIT_RATIOS:
        if abs(r - u) / u < Decimal("0.001"):
            return u
    return None


def _rank(r: ExtractedFieldRecord) -> tuple:
    tier = r.source_tier.value if r.source_tier else 9
    return (tier, _METHOD_RANK.get(r.method, 5), -r.confidence)


def _canonical_period(p: str | None) -> str:
    if p and p.startswith("AS_OF"):
        return "AS_OF"
    return p or "OFFER"


# ---------------------------------------------------------------- main


class Reconciler:
    def __init__(self) -> None:
        self.catalogue = {f.field_name: f for f in load_fields().fields}
        self.exceptions: list[ExceptionRecord] = []

    def _exc(self, category: ExceptionCategory, subject: str, message: str, spec: FieldSpec | None,
             candidates: list[ExtractedFieldRecord] | None = None, blocks: bool | None = None) -> None:
        critical = bool(spec and spec.criticality == "critical")
        self.exceptions.append(ExceptionRecord(
            exception_id=f"E{len(self.exceptions) + 1:03d}", category=category,
            severity=Severity.CRITICAL if critical else Severity.NON_CRITICAL, subject=subject, message=message,
            candidates=[{"value": _jsonable(c.value), "unit": c.unit, "source": c.citation.label() if c.citation
                         else c.source_file, "confidence": str(c.confidence), "method": c.method.value if c.method
                         else None, "tier": c.source_tier.value if c.source_tier else None,
                         "quote": c.citation.quote if c.citation else None} for c in (candidates or [])],
            blocks_conclusion=critical if blocks is None else blocks))

    def resolve_group(self, field: str, period: str, cands: list[ExtractedFieldRecord]) -> ExtractedFieldRecord:
        spec = self.catalogue.get(field)
        ordered = sorted(cands, key=_rank)
        reliable = [c for c in ordered if c.confidence >= REVIEW_THRESHOLD]
        weak = [c for c in ordered if c.confidence < REVIEW_THRESHOLD]
        best = (reliable or ordered)[0].model_copy(deep=True)
        best.criticality = Criticality.CRITICAL if spec and spec.criticality == "critical" else Criticality.NON_CRITICAL
        subject = f"{field}[{period}]"

        disagree = [c for c in reliable[1:] if not same_value(best, c)]
        agree = [c for c in reliable[1:] if same_value(best, c)]
        if disagree:
            ratios = {unit_ratio(best, c) for c in disagree} - {None}
            if ratios:
                self._exc(ExceptionCategory.UNIT_MISMATCH, subject,
                          f"Sources differ by a factor of {', '.join(str(int(r)) for r in sorted(ratios))}: "
                          "check the unit caption of each table.", spec, [best, *disagree], blocks=True)
            else:
                self._exc(ExceptionCategory.CONFLICTING_VALUES, subject,
                          "Reliable sources disagree. The highest-ranked source is shown provisionally; the reviewer "
                          "must choose a value and give a reason.", spec, [best, *disagree])
            best.validation_status = ValidationStatus.CONFLICT
        elif not reliable:
            best.validation_status = ValidationStatus.NEEDS_REVIEW
            self._exc(ExceptionCategory.LOW_CONFIDENCE, subject,
                      f"Only low-confidence evidence (best {best.confidence}); verify against the page image.", spec,
                      ordered, blocks=False)
        else:
            docs = {c.citation.doc_id for c in [best, *agree] if c.citation}
            best.validation_status = ValidationStatus.CORROBORATED if len(docs) > 1 else ValidationStatus.VERIFIED
        best.corroborations = [c.citation for c in agree if c.citation]
        notes = [best.note] if best.note else []
        weak_disagree = [c for c in weak if not same_value(best, c)]
        if weak_disagree:
            notes.append(f"{len(weak_disagree)} low-confidence reading(s) disagree and were not used as evidence.")
        best.note = " ".join(notes) or None
        return best

    def run(self, candidates: list[ExtractedFieldRecord], profile: str = "mainboard"
            ) -> tuple[list[ExtractedFieldRecord], list[ExtractedFieldRecord]]:
        groups: dict[tuple[str, str], list[ExtractedFieldRecord]] = defaultdict(list)
        for c in candidates:
            groups[(c.field_name, _canonical_period(c.period))].append(c)
        resolved, supplementary = [], []
        for (field, period), cands in sorted(groups.items()):
            rec = self.resolve_group(field, period, cands)
            rec.period = period
            (resolved if field in self.catalogue else supplementary).append(rec)
        from .derive import derive

        by_field = {r.field_name: r for r in [*resolved, *supplementary]
                    if r.validation_status != ValidationStatus.CONFLICT}
        have = {(r.field_name, r.period) for r in resolved}
        resolved += [d for d in derive(by_field) if (d.field_name, d.period) not in have]
        resolved += self._approved_inputs({(r.field_name, r.period) for r in resolved})
        resolved += self._missing(resolved, profile)
        for i, r in enumerate(resolved, start=1):
            r.record_id = f"F{i:04d}"
        return resolved, supplementary

    # -------------------------------------------------------------- internal inputs

    def _approved_inputs(self, present: set[tuple[str, str]]) -> list[ExtractedFieldRecord]:
        ai = load_approved_inputs()
        out = []
        for name, inp in ai.inputs.items():
            spec = self.catalogue.get(name)
            if spec is None or inp.value is None:
                continue
            period = "OFFER" if spec.periods == "offer" else "AS_OF"
            if (name, period) in present:
                continue
            prov = inp.provenance
            value = inp.value
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                value = Decimal(str(value))
            if isinstance(value, list):
                value = [str(v) for v in value]
            clean = inp.supports_clean_pass
            rec = ExtractedFieldRecord(
                field_name=name, value=value, unit=inp.unit, period=period, source_file=Path(ai.source_file).name,
                page_or_section=f"approved inputs ({prov.value})", confidence=Decimal(1) if clean else Decimal("0.5"),
                validation_status=ValidationStatus.VERIFIED if clean else ValidationStatus.NEEDS_REVIEW,
                criticality=Criticality.CRITICAL if spec.criticality == "critical" else Criticality.NON_CRITICAL,
                raw_value=str(inp.value), method=ExtractionMethod.REVIEWER_INPUT,
                citation=Citation(doc_id="APPROVED_INPUTS", source_file=Path(ai.source_file).name,
                                  section=f"inputs.{name}", quote=None),
                source_tier=SourceTier(4), note="; ".join(filter(None, [*inp.flags, inp.note or None])) or None)
            out.append(rec)
            if not clean:
                cat = ExceptionCategory.UNVERIFIED_INPUT
                msg = {InputProvenance.SAMPLE_DERIVED: "Internal figure taken from the sample workbook; needs an "
                                                       "approved source (owner, date, approver).",
                       InputProvenance.REVIEWER_ESTIMATE: "Reviewer-entered estimate, not an approved figure.",
                       InputProvenance.UNVERIFIED_MARKET: "Unverified market data (no dated snapshot); shown with a "
                                                          "non-reliance caveat and never used in a policy test."
                       }.get(prov, "Internal input lacks approval metadata.")
                self._exc(cat, f"{name}[{period}]", msg, spec, [rec],
                          blocks=False if prov == InputProvenance.UNVERIFIED_MARKET else None)
        return out

    def _missing(self, resolved: list[ExtractedFieldRecord], profile: str) -> list[ExtractedFieldRecord]:
        have: dict[str, set[str]] = defaultdict(set)
        for r in resolved:
            have[r.field_name].add(r.period)
        restated_periods = sorted(have.get("revenue_from_operations", set())) or ["FY_LATEST"]
        out = []
        for name, spec in self.catalogue.items():
            if profile not in spec.profiles:
                continue
            periods = restated_periods if spec.periods == "restated" else (
                ["OFFER"] if spec.periods == "offer" else ["AS_OF"])
            for p in periods:
                if p in have.get(name, set()):
                    continue
                crit = spec.criticality == "critical"
                rec = ExtractedFieldRecord(
                    field_name=name, value=None, unit=spec.unit, period=p, confidence=Decimal(0),
                    validation_status=ValidationStatus.MISSING,
                    criticality=Criticality.CRITICAL if crit else Criticality.NON_CRITICAL,
                    note="Not found in any provided source; never invented.")
                out.append(rec)
                self._exc(ExceptionCategory.MISSING_FIELD, f"{name}[{p}]",
                          "No source provides this field." + (" Critical: blocks the overall conclusion." if crit
                                                               else ""), spec)
        return out


def _jsonable(v: Any) -> Any:
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, (dt.date, dt.datetime)):
        return v.isoformat()
    return v


def write_reconciled(run_dir: Path, resolved: list[ExtractedFieldRecord], supplementary: list[ExtractedFieldRecord],
                     exceptions: list[ExceptionRecord]) -> None:
    with (run_dir / "fields.jsonl").open("w", encoding="utf-8") as fh:
        for r in resolved:
            fh.write(json.dumps(r.model_dump(mode="json"), ensure_ascii=False) + "\n")
    with (run_dir / "supplementary.jsonl").open("w", encoding="utf-8") as fh:
        for r in supplementary:
            fh.write(json.dumps(r.model_dump(mode="json"), ensure_ascii=False) + "\n")
    with (run_dir / "exceptions.jsonl").open("w", encoding="utf-8") as fh:
        for e in exceptions:
            fh.write(json.dumps(e.model_dump(mode="json"), ensure_ascii=False) + "\n")


def load_fields_jsonl(run_dir: Path, name: str = "fields.jsonl") -> list[ExtractedFieldRecord]:
    with (run_dir / name).open(encoding="utf-8") as fh:
        return [ExtractedFieldRecord.model_validate_json(x) for x in fh if x.strip()]


def load_all_values(run_dir: Path, apply_overrides: bool = True) -> list[ExtractedFieldRecord]:
    """Catalogue fields plus supplementary helper values (e.g. total liabilities for identity checks).

    With apply_overrides (default) reviewer overrides are layered on top: these are the effective values every
    downstream step uses. Pass False to get the values exactly as extracted.
    """
    from .overrides import apply, load_overrides

    extra = load_fields_jsonl(run_dir, "supplementary.jsonl") if (run_dir / "supplementary.jsonl").exists() else []
    values = load_fields_jsonl(run_dir) + extra
    return apply(values, load_overrides(run_dir)) if apply_overrides else values
