"""Fields the RHP implies but does not print, derived in code with full lineage (never by an LLM).

Each derived record has method DERIVED, a formula in its note, the inputs' citations as corroborations, and a
confidence no higher than its weakest input. Derivations run after reconciliation, on resolved values only.
"""

from __future__ import annotations

import re
from decimal import Decimal

from .models import Citation, Criticality, ExtractedFieldRecord, ExtractionMethod, ValidationStatus


def _key(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _derived(field: str, value, unit: str, inputs: list[ExtractedFieldRecord], formula: str) -> ExtractedFieldRecord:
    cits = [i.citation for i in inputs if i.citation]
    primary: Citation | None = cits[0] if cits else None
    conf = min((i.confidence for i in inputs), default=Decimal(0))
    status = ValidationStatus.VERIFIED if all(
        i.validation_status in (ValidationStatus.VERIFIED, ValidationStatus.CORROBORATED) for i in inputs
    ) else ValidationStatus.NEEDS_REVIEW
    return ExtractedFieldRecord(
        field_name=field, value=value, unit=unit, period="OFFER", source_file=primary.source_file if primary else None,
        page_or_section=", ".join(sorted({c.label().split(" ", 1)[-1] if " p. " not in c.label() else
                                          "p. " + c.label().split(" p. ")[-1] for c in cits})),
        confidence=conf, validation_status=status, criticality=Criticality.NON_CRITICAL, raw_value=None,
        method=ExtractionMethod.DERIVED, citation=primary, corroborations=cits[1:], source_tier=inputs[0].source_tier,
        note=f"DERIVED: {formula}")


def derive(fields: dict[str, ExtractedFieldRecord]) -> list[ExtractedFieldRecord]:
    out: list[ExtractedFieldRecord] = []
    g = fields.get
    sellers, pre, ofs = g("selling_shareholders"), g("pre_issue_shares"), g("ofs_shares")
    promoters, group, prom_pre = g("promoters"), g("_promoter_group_members"), g("promoter_shares_pre")

    if prom_pre and sellers and promoters and isinstance(sellers.value, list):
        members = {_key(n) for n in (promoters.value or [])} | {_key(n) for n in ((group.value if group else []) or [])}
        offered = [r for r in sellers.value if _key(r["name"]) in members]
        sold = sum(r["offered_shares"] for r in offered)
        inputs = [prom_pre, sellers, promoters] + ([group] if group else [])
        out.append(_derived("promoter_shares_post", int(prom_pre.value) - sold, "shares", inputs,
                            f"promoter + promoter group pre-offer {int(prom_pre.value):,} − shares they offer {sold:,} "
                            f"({', '.join(r['name'] for r in offered)})"))

    if pre and ofs:
        exempt = g("_lockin_exempt")
        seller_keys = {_key(r["name"]): r["offered_shares"] for r in (sellers.value if sellers else []) or []}
        ex_shares = 0
        ex_desc = []
        if exempt and isinstance(exempt.value, list):
            for e in exempt.value:
                remaining = e["shares"] - seller_keys.get(_key(e["holder"]), 0)
                ex_shares += remaining
                ex_desc.append(f"{e['holder']} {remaining:,}")
        inputs = [pre, ofs] + ([g("_lockin_statement")] if g("_lockin_statement") else []) + ([exempt] if exempt else [])
        locked = int(pre.value) - int(ofs.value) - ex_shares
        out.append(_derived("locked_in_shares_post", locked, "shares", inputs,
                            f"pre-offer shares {int(pre.value):,} − offered {int(ofs.value):,} − lock-in-exempt AIF "
                            f"holdings {ex_shares:,} ({'; '.join(ex_desc) or 'none'}); promoter shares are locked "
                            "18 months (minimum contribution) or 6 months. Anchor shares (30/90-day lock-in) are "
                            "additional and handled in the free-float metric."))
    return out
