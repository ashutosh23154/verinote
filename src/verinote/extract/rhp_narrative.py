"""Narrative RHP fields: competitive strengths, strategies, top risk factors, industry outline, peer table.

Headings are read from bold font spans inside the field's own section (section map), so they are the issuer's
own words with a page each. No summarising happens here: the IC note's narrative step (optional LLM, labelled)
builds on these verified headings.
"""

from __future__ import annotations

import re
from typing import Any

import pymupdf

from ..models import DocumentRecord, ExtractedFieldRecord, ExtractionMethod
from ..parse.numbers import parse_number
from ..parse.pdf import ParsedPdf
from ..parse.sections import Section
from .rhp_text import SectionText, _rec

_TABLEISH = re.compile(r"^(particulars|unit|as of|as at|for the|ended|months|march|june|\d{4}|sr\.?|s\. no)|paid report|commissioned", re.IGNORECASE)


def bold_lines(doc: pymupdf.Document, pdf_page: int) -> list[str]:
    out = []
    for b in doc[pdf_page - 1].get_text("dict")["blocks"]:
        for ln in b.get("lines", []):
            spans = [s for s in ln["spans"] if s["text"].strip()]
            if spans and all((s["flags"] & 16) or "Bold" in s["font"] for s in spans):
                out.append(" ".join(s["text"].strip() for s in spans))
    return out


def _squash(s: str) -> str:
    return re.sub(r"\s+", "", s).upper()


def headings_between(doc: pymupdf.Document, pages: range, start: str, stop_caps: bool = True,
                     min_words: int = 4) -> list[tuple[str, int]]:
    """Bold lines after a heading containing `start` (spacing-insensitive) until the next all-caps heading."""
    found, out = False, []
    for p in pages:
        for line in bold_lines(doc, p):
            if not found:
                if _squash(start) in _squash(line):
                    found = True
                continue
            if stop_caps and line.isupper() and len(line) > 6:
                return out
            if len(line.split()) >= min_words and not _TABLEISH.match(line):
                out.append((line.rstrip(".;"), p))
    return out


def risk_headings(doc: pymupdf.Document, pages: range, limit: int = 10) -> list[tuple[str, int]]:
    """Numbered risk-factor headings: a bold 'N.' line followed by bold heading lines."""
    out: list[tuple[str, int]] = []
    for p in pages:
        lines = bold_lines(doc, p)
        i = 0
        while i < len(lines):
            if re.fullmatch(r"\d{1,3}\.", lines[i]):
                parts, j = [], i + 1
                while j < len(lines) and not re.fullmatch(r"\d{1,3}\.", lines[j]):
                    parts.append(lines[j])
                    if lines[j].rstrip().endswith("."):
                        break
                    j += 1
                if parts:
                    out.append((" ".join(parts), p))
                    if len(out) >= limit:
                        return out
                i = j
            i += 1
    return out


_PEER = re.compile(r"([A-Z][A-Za-z()&.\- ]+? Limited) (Consolidated|Standalone) ([\d,]+\.\d{2}) ([\d.]+) ([\d,]+\.\d{2}) "
                   r"([\d.]+) ([\d.]+) ([\d.]+) (NA|[\d.]+) ([\d.]+)")


def extract_rhp_narrative(doc: DocumentRecord, pdf: ParsedPdf, sections: dict[str, Section]
                          ) -> tuple[list[ExtractedFieldRecord], list[dict[str, Any]]]:
    out: list[ExtractedFieldRecord] = []
    issues: list[dict[str, Any]] = []
    with pymupdf.open(pdf.path) as d:
        biz = sections.get("our_business")
        if biz:
            for field, start in (("competitive_strengths", "OUR STRENGTHS"), ("business_strategies", "OUR STRATEGIES")):
                hs = headings_between(d, biz.pages(), start)
                if hs:
                    out.append(_rec(doc, pdf, field, [h for h, _ in hs], None, "OFFER", hs[0][1], hs[0][0],
                                    "our_business", method=ExtractionMethod.TEXT_PATTERN,
                                    note=f"{len(hs)} headings, PDF pp. {hs[0][1]}-{hs[-1][1]}."))
                else:
                    issues.append({"field": field, "issue": f"no bold headings after {start}"})
        rf = sections.get("risk_factors")
        if rf:
            hs = risk_headings(d, rf.pages())
            if hs:
                out.append(_rec(doc, pdf, "risk_factors", [h for h, _ in hs], None, "OFFER", hs[0][1], hs[0][0][:200],
                                "risk_factors", note=f"First {len(hs)} internal risk factors in RHP order (the "
                                "RHP orders by materiality as assessed by the issuer)."))
            else:
                issues.append({"field": "risk_factors", "issue": "no numbered bold risk headings"})
        ind = sections.get("industry_overview")
        if ind:
            hs = [(h, p) for p in ind.pages() for h in bold_lines(d, p)
                  if re.search(r"defen[cs]e", h, re.IGNORECASE) and len(h.split()) >= 3 and not _TABLEISH.match(h)]
            seen, uniq = set(), []
            for h, p in hs:
                if h.lower() not in seen:
                    seen.add(h.lower())
                    uniq.append((h, p))
            if uniq:
                out.append(_rec(doc, pdf, "industry_outlook", [h for h, _ in uniq[:8]], None, "OFFER", uniq[0][1],
                                uniq[0][0], "industry_overview",
                                note="Outline of defence-related headings in the industry chapter (F&S report)."))
    bop = sections.get("basis_for_offer_price")
    if bop:
        s = SectionText(pdf, bop.pages())
        rows = []
        page = None
        for m in _PEER.finditer(s.text):
            page = page or s.page_of(m.start())
            name, basis, rev, fv, px, pe, eps_b, eps_d, ronw, nav = m.groups()
            rows.append({"company": name.strip(), "basis": basis, "revenue_inr_million": str(parse_number(rev)),
                         "face_value": fv, "close_price": str(parse_number(px)), "pe": pe, "eps_basic": eps_b,
                         "eps_diluted": eps_d, "ronw_pct": None if ronw == "NA" else ronw, "nav": nav})
        if rows:
            out.append(_rec(doc, pdf, "peer_comparison", rows, "table", "AS_OF", page,
                            f"{rows[0]['company']} {rows[0]['basis']} … P/E {rows[0]['pe']}", "basis_for_offer_price",
                            method=ExtractionMethod.TABLE,
                            note="Peer P/E on BSE close of the date stated in the RHP ÷ diluted EPS; RoNW NA where "
                                 "the RHP prints NA."))
        else:
            issues.append({"field": "peer_comparison", "issue": "peer rows not matched"})
    return out, issues

