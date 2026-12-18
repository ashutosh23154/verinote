"""Reviewer overrides, layered on top of reconciled values. The extracted record is never modified.

runs/<case>/overrides.json maps "field|period" to {value, reason, by, at, extracted}. Effective values are the
reconciled records with overrides applied: status OVERRIDDEN, method REVIEWER_INPUT, and a note that keeps the
extracted value and the reason. Calculations, policy tests and outputs all read effective values.
"""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from .models import ExtractedFieldRecord, ExtractionMethod, ValidationStatus


def key(field: str, period: str | None) -> str:
    return f"{field}|{period or 'OFFER'}"


def load_overrides(run_dir: Path) -> dict[str, dict[str, Any]]:
    p = run_dir / "overrides.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def save_overrides(run_dir: Path, data: dict[str, dict[str, Any]]) -> None:
    (run_dir / "overrides.json").write_text(json.dumps(data, indent=1, default=str), encoding="utf-8")


def coerce(value: Any, like: Any) -> Any:
    """Parse a reviewer's typed value to the type of the extracted value (number, date or text)."""
    if isinstance(value, str):
        v = value.strip().replace(",", "").replace("₹", "")
        if isinstance(like, (Decimal, int, float)) or like is None:
            try:
                return Decimal(v)
            except InvalidOperation:
                if like is not None:
                    raise ValueError(f"'{value}' is not a number") from None
        if isinstance(like, dt.date) or (isinstance(like, str) and len(like) == 10 and like[4:5] == "-"):
            try:
                return dt.date.fromisoformat(v)
            except ValueError:
                raise ValueError(f"'{value}' is not a date (YYYY-MM-DD)") from None
        return value.strip()
    if isinstance(value, float):
        return Decimal(str(value))
    return value


def apply(records: list[ExtractedFieldRecord], overrides: dict[str, dict[str, Any]]) -> list[ExtractedFieldRecord]:
    if not overrides:
        return records
    out = []
    for r in records:
        o = overrides.get(key(r.field_name, r.period))
        if o is None:
            out.append(r)
            continue
        e = r.model_copy(deep=True)
        e.value = coerce(str(o["value"]), r.value)
        e.validation_status = ValidationStatus.OVERRIDDEN
        e.method = ExtractionMethod.REVIEWER_INPUT
        e.confidence = Decimal(1)
        e.note = f"OVERRIDDEN by {o.get('by')}: {o.get('reason')} (extracted: {o.get('extracted')})"
        out.append(e)
    return out
