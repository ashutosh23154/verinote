"""Demo mode: mask bank-internal figures for screenshots that go into the public repository.

Two layers, so one mistake cannot leak a value:
1. Structural: values of internal fields (catalogue group "internal", reviewer inputs), metrics derived from them
   (allocation, holdings, limits, headroom, GMP), the actual values and internal thresholds of limit rules, and page
   images of non-public documents (policy extract, exposure summary, licensed rating rationale) are replaced.
2. Scrubbing: every string shown passes through `scrub`, which replaces any term from the local denylist
   (data/local/sensitive_terms.txt, built from internal inputs and the sample outputs) with a mask.
Public RHP and exchange facts are shown as they are.
"""

from __future__ import annotations

import re
from functools import cache
from typing import Any

from .catalogue import load_fields
from .paths import LOCAL_DIR

MASK = "▒▒▒▒"
INTERNAL_METRIC_PREFIXES = ("application_", "limit_", "headroom_", "expected_allotment_", "post_issue_holding_pct",
                            "holding_cap_shares", "breakeven_oversubscription", "gmp_premium_pct")
INTERNAL_RULES = {"internal_limit_single_ipo", "internal_limit_total_ipo", "regulatory_single_entity",
                  "regulatory_aggregate_equity", "regulatory_investee_capital", "bank_holding_max",
                  "industry_group_allotment_max"}
EXTRA_INTERNAL_FIELDS = {"grey_market_premium", "oversubscription_scenarios", "proposed_application_amount"}


@cache
def internal_fields() -> frozenset[str]:
    return frozenset({f.field_name for f in load_fields().fields if f.group == "internal"} | EXTRA_INTERNAL_FIELDS)


@cache
def _deny() -> tuple[list[re.Pattern[str]], list[str]]:
    p = LOCAL_DIR / "sensitive_terms.txt"
    nums, words = [], []
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            t = line.strip()
            if not t or t.startswith("#"):
                continue
            if re.fullmatch(r"[\d.,]+", t):
                plain = t.replace(",", "")
                # digits of the number, optionally with Indian or western thousands separators
                body = r",?".join(re.escape(ch) for ch in plain)
                nums.append(re.compile(rf"(?<![\d.]){body}(?![\d])"))
            else:
                words.append(t.lower())
    return nums, words


class Masker:
    def __init__(self, enabled: bool):
        self.on = enabled

    def scrub(self, v: Any) -> Any:
        if not self.on or v is None:
            return v
        s = str(v)
        nums, words = _deny()
        for rx in nums:
            s = rx.sub(MASK, s)
        low = s.lower()
        for w in words:
            i = low.find(w)
            while i >= 0:
                s = s[:i] + MASK + s[i + len(w):]
                low = s.lower()
                i = low.find(w, i + len(MASK))
        return s

    def field_value(self, field: str, value: Any, method: str | None = None) -> Any:
        if self.on and (field in internal_fields() or method == "reviewer_input" and field in internal_fields()):
            return MASK
        return self.scrub(value)

    def is_internal_field(self, field: str) -> bool:
        return field in internal_fields()

    def metric_value(self, metric: str, display: Any, status: str | None = None) -> Any:
        if self.on and (metric.startswith(INTERNAL_METRIC_PREFIXES) or status == "PROVISIONAL"):
            return MASK
        return self.scrub(display)

    def rule_text(self, rule_id: str, text: Any, *, kind: str) -> Any:
        """kind: actual | threshold | note | rule."""
        if not self.on or text is None:
            return text
        if rule_id in INTERNAL_RULES and kind in ("actual", "note"):
            return MASK
        if rule_id.startswith("internal_limit") and kind in ("threshold", "rule"):
            return re.sub(r"\d+(\.\d+)?\s*%", f"{MASK}%", str(text))
        return self.scrub(text)

    def page_allowed(self, confidentiality: str) -> bool:
        return not self.on or confidentiality == "public"
