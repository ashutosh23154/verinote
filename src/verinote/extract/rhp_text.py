"""Deterministic extraction of RHP text fields (cover, offer, capital structure, timetable, management, legal).

Each pattern runs only inside the section the field belongs to (from the TOC section map), so a match elsewhere
in 554 pages (definitions, risk factors) cannot be picked by accident. Every record carries the verbatim match as
its quote. Patterns follow SEBI ICDR standard wording, so most carry over to other RHPs; anything unmatched is
reported as a missing field, never guessed.
"""

from __future__ import annotations

import bisect
import re
from decimal import Decimal
from typing import Any

from ..models import (
    Citation,
    Criticality,
    DocumentRecord,
    ExtractedFieldRecord,
    ExtractionMethod,
    ValidationStatus,
)
from ..parse.numbers import parse_date, parse_number
from ..parse.pdf import ParsedPdf, locate, normalise_ws
from ..parse.sections import Section

TEXT_CONF = Decimal("0.93")


class SectionText:
    def __init__(self, pdf: ParsedPdf, pages: range):
        self.pdf = pdf
        self.starts: list[int] = []
        self.pages: list[int] = []
        parts, pos = [], 0
        for p in pages:
            t = normalise_ws(pdf.page(p).text)
            self.starts.append(pos)
            self.pages.append(p)
            parts.append(t)
            pos += len(t) + 1
        self.text = " ".join(parts)

    def page_of(self, offset: int) -> int:
        return self.pages[bisect.bisect_right(self.starts, offset) - 1]

    def search(self, pattern: str, flags: int = re.IGNORECASE) -> tuple[re.Match[str], int] | None:
        m = re.search(pattern, self.text, flags)
        return (m, self.page_of(m.start())) if m else None


def _rec(doc: DocumentRecord, pdf: ParsedPdf, field: str, value: Any, unit: str | None, period: str, page: int,
         quote: str, section: str, raw: str | None = None, method: ExtractionMethod = ExtractionMethod.TEXT_PATTERN,
         note: str | None = None, conf: Decimal = TEXT_CONF) -> ExtractedFieldRecord:
    printed = pdf.page(page).printed_label
    try:
        bbox = locate(pdf.path, page, quote[:80])
    except Exception:  # noqa: BLE001  (a highlight box is best-effort; the quote and page are what count)
        bbox = None
    cit = Citation(doc_id=doc.doc_id, source_file=doc.file_name, pdf_page=page, printed_page=printed,
                   section=section, quote=quote[:300], bbox=bbox)
    return ExtractedFieldRecord(
        field_name=field, value=value, unit=unit, period=period, source_file=doc.file_name,
        page_or_section=f"p. {printed}" if printed else f"PDF p. {page}", confidence=conf,
        validation_status=ValidationStatus.NEEDS_REVIEW, criticality=Criticality.NON_CRITICAL, raw_value=raw,
        method=method, citation=cit, source_tier=doc.source_tier, note=note)


def _int(s: str) -> int:
    v = parse_number(s)
    if v is None:
        raise ValueError(s)
    return int(v)


def _split_names(s: str) -> list[str]:
    parts = re.split(r",\s*|\s+and\s+", s, flags=re.IGNORECASE)
    return [p.strip().title().replace("’S", "’s").replace("D’souza", "D’Souza") for p in parts if p.strip()]


# (field, section, pattern, group, transform, unit, period, note)
PATTERNS: list[tuple] = [
    ("issuer_name", "cover", r"\b((?:(?!BOOK\b|BUILT\b|OFFER\b)[A-Z&]+ )+LIMITED) CORPORATE IDENTITY NUMBER", 1,
     lambda s: s.title(), None, "OFFER", None),
    ("cin", "cover", r"CORPORATE IDENTITY NUMBER:\s*([LU]\d{5}[A-Z]{2}\d{4}[A-Z]{3}\d{6})", 1, None, None, "OFFER", None),
    ("registered_office", "cover", r"REGISTERED OFFICE CORPORATE OFFICE .*? (No\.?\s?\d.+?India) ", 1, None, None, "OFFER", None),
    ("promoters", "cover", r"OUR PROMOTERS?:\s*(.+?)\s+DETAILS OF THE OFFER", 1, _split_names, None, "OFFER", None),
    ("listing_exchanges", "cover", r"proposed to be listed on the Stock Exchanges, being (BSE Limited).+?and (National Stock Exchange of India Limited)",
     0, lambda s: ["BSE", "NSE"], None, "OFFER", None),
    ("lead_managers", "cover", r"BOOK RUNNING LEAD MANAGERS .*? TELEPHONE AND E-MAIL (.+?) REGISTRAR TO THE OFFER", 1,
     lambda s: re.findall(r"([A-Z][A-Za-z&. ]+? (?:Limited|LLP|Private Limited))",
                          re.sub(r"\(formerly known as [^)]*\)", "", s)), None, "OFFER", None),
    ("registrar", "cover", r"NAME OF THE REGISTRAR CONTACT PERSON TELEPHONE AND E-MAIL (.+? Limited)", 1, None, None, "OFFER", None),
    ("anchor_bid_date", "cover", r"ANCHOR INVESTOR BIDDING DATE \w+, (\w+ \d{1,2}, \d{4})", 1, parse_date, None, "OFFER", None),
    ("issue_open_date", "cover", r"BID/OFFER OPENS ON \w+, (\w+ \d{1,2}, \d{4})", 1, parse_date, None, "OFFER", None),
    ("issue_close_date", "cover", r"BID/OFFER CLOSES ON\s?(?:\(\d\))? \w+, (\w+ \d{1,2}, \d{4})", 1, parse_date, None, "OFFER", None),
    ("face_value", "cover", r"Equity Shares of face value of ₹\s?(\d+) each", 1, lambda s: Decimal(s), "INR", "OFFER", None),
    ("ofs_shares", "the_offer", r"Offer for Sale\s?\(?\d?\)?\s*Up to ([\d,]+) Equity Shares", 1, _int, "shares", "OFFER", None),
    ("shares_employee_reservation", "the_offer", r"Employee Reservation Portion\s?\(?\d?\)?\s*Up to ([\d,]+) Equity Shares", 1, _int,
     "shares", "OFFER", None),
    ("pre_issue_shares", "the_offer", r"Equity Shares outstanding prior to and after the Offer.{0,80}?([\d,]{7,}) Equity Shares", 1, _int,
     "shares", "OFFER", None),
    ("post_issue_shares", "the_offer", r"Equity Shares outstanding prior to and after the Offer.{0,80}?([\d,]{7,}) Equity Shares", 1, _int,
     "shares", "OFFER", "Pre- and post-offer share count are stated together: an offer for sale creates no new shares."),
    ("objects_of_issue", "objects", r"(The objects of the Offer are .+?\.)", 1, None, None, "OFFER", None),
    ("allotment_date", "terms_of_offer", r"Finalisation of Basis of Allotment with the Designated Stock Exchange On or about \w+, (\w+ \d{1,2}, \d{4})",
     1, parse_date, None, "OFFER", "Date of finalisation of the basis of allotment."),
    ("listing_date", "terms_of_offer", r"Commencement of trading of the Equity Shares on the Stock Exchanges On or about \w+, (\w+ \d{1,2}, \d{4})",
     1, parse_date, None, "OFFER", None),
    ("incorporation_date", "history_corporate_matters", r"certificate of incorporation dated (\w+ \d{1,2}, \d{4})", 1, parse_date,
     None, "OFFER", "Original certificate of incorporation."),
    ("sector", "our_business", r"Overview (We are a global ([a-z ]+?) original equipment manufacturer)", 2,
     lambda s: s.strip().capitalize(), None, "OFFER", None),
    ("business_description", "our_business", r"Overview (We are .+?\. We design, develop and manufacture .+?\.)", 1, None, None, "OFFER", None),
    ("wilful_defaulter_statement", "other_regulatory_disclosures",
     r"(none of our Company, Promoters or Directors have been declared as Wilful Defaulters or Fraudulent Borrowers)", 1,
     None, None, "OFFER", None),
    ("weighted_avg_ronw", "basis_for_offer_price", r"Weighted Average ([\d.]+) #?As certified", 1, Decimal, "percent", "OFFER", None),
]


def extract_rhp_text(doc: DocumentRecord, pdf: ParsedPdf, sections: dict[str, Section]
                     ) -> tuple[list[ExtractedFieldRecord], list[dict[str, Any]]]:
    out: list[ExtractedFieldRecord] = []
    issues: list[dict[str, Any]] = []
    cache: dict[str, SectionText] = {}

    def st(key: str) -> SectionText | None:
        if key not in sections:
            return None
        if key not in cache:
            cache[key] = SectionText(pdf, sections[key].pages())
        return cache[key]

    for field, sec, pat, grp, fn, unit, period, note in PATTERNS:
        if any(r.field_name == field for r in out):
            continue
        s = st(sec)
        hit = s.search(pat) if s else None
        if not hit:
            issues.append({"field": field, "section": sec, "issue": "pattern not matched"})
            continue
        m, page = hit
        raw = m.group(grp)
        try:
            val = fn(raw) if fn else raw.strip()
        except (ValueError, ArithmeticError):
            issues.append({"field": field, "section": sec, "issue": f"could not parse {raw!r}"})
            continue
        out.append(_rec(doc, pdf, field, val, unit, period, page, m.group(0), sec, raw=raw, note=note))

    out += _shareholding(doc, pdf, st("capital_structure"), issues)
    out += _lockin(doc, pdf, st("capital_structure"), issues)
    out += _selling_shareholders(doc, pdf, st("other_regulatory_disclosures"), issues)
    out += _directors(doc, pdf, st("our_management"), issues)
    out += _litigation(doc, pdf, st("risk_factors"), issues)
    out += _contingent(doc, pdf, st("contingent_liabilities_summary"), issues)
    out += _issue_type(doc, pdf, st("cover"), issues)
    out += _shareholder_reservation(doc, pdf, st("the_offer"), issues)
    return out, issues


def _issue_type(doc, pdf, s, issues):
    if not s:
        return []
    hit = s.search(r"TYPE FRESH ISSUE SIZE OFFER FOR SALE SIZE TOTAL OFFER SIZE ELIGIBILITY AND SHARE RESERVATION "
                   r"(Offer for Sale|Fresh Issue and Offer for Sale|Fresh Issue) (Not applicable|Up to [\d,]+ Equity Shares)")
    if not hit:
        issues.append({"field": "issue_type", "issue": "offer type table not matched on cover"})
        return []
    m, page = hit
    kind, fresh = m.group(1), m.group(2)
    recs = [_rec(doc, pdf, "issue_type", kind, None, "OFFER", page, m.group(0), "cover")]
    if fresh.lower() == "not applicable":
        for f, u in (("fresh_issue_shares", "shares"), ("fresh_issue_amount", "INR_crore")):
            recs.append(_rec(doc, pdf, f, 0 if u == "shares" else Decimal(0), u, "OFFER", page, m.group(0), "cover",
                             raw="Not applicable", note="No fresh issue: offer is entirely an offer for sale."))
    else:
        recs.append(_rec(doc, pdf, "fresh_issue_shares", _int(fresh.split()[2]), "shares", "OFFER", page,
                         m.group(0), "cover", raw=fresh))
    return recs


def _shareholding(doc, pdf, s, issues):
    """Promoter (A) and promoter group (B) totals from the pre-offer shareholding table."""
    if not s:
        return []
    out = []
    a = s.search(r"Total \(A\) ([\d,]+) ([\d.]+)")
    b = s.search(r"Promoter Group \(B\) (.+?) ([\d,]{5,}) [\d.]+ ([\d.]+)")
    if a:
        m, page = a
        out.append(_rec(doc, pdf, "_promoter_shares_only", _int(m.group(1)), "shares", "OFFER", page, m.group(0),
                        "capital_structure", raw=m.group(1)))
    if b:
        mb, pb = b
        out.append(_rec(doc, pdf, "_promoter_group_members", [mb.group(1).rstrip("^*% ").strip()], None, "OFFER", pb,
                        mb.group(0), "capital_structure", raw=mb.group(1)))
    if a and b:
        (ma, pa), (mb, pb) = a, b
        total = _int(ma.group(1)) + _int(mb.group(2))
        rec = _rec(doc, pdf, "promoter_shares_pre", total, "shares", "OFFER", pa,
                   f"{ma.group(0)} … Promoter Group (B) {mb.group(1)} {mb.group(2)}", "capital_structure",
                   raw=f"{ma.group(1)} + {mb.group(2)}", method=ExtractionMethod.DERIVED,
                   note="Promoters (A) + promoter group (B), pre-offer.")
        out.append(rec)
    else:
        issues.append({"field": "promoter_shares_pre", "issue": "promoter/promoter group totals not found"})
    return out


_SELLER = re.compile(r"([A-Z][A-Za-z0-9’'.,\-* ]+?(?: L\.P\.| LLC| LLP| Limited| Pte\. Ltd\.)?)\*? Up to ([\d,]+) Equity Shares")


def _selling_shareholders(doc, pdf, s, issues):
    if not s:
        return []
    hit = s.search(r"Approvals from the Selling Shareholders (.+?)(?:Prohibition by SEBI|Eligibility for the Offer)")
    if not hit:
        issues.append({"field": "selling_shareholders", "issue": "selling shareholder approval table not found"})
        return []
    m, page = hit
    rows = []
    for nm, sh in _SELLER.findall(m.group(1)):
        # strip trailing columns of the previous row (consent dates, "Not applicable") that precede the name
        name = re.sub(r"^(?:(?:Not applicable|[A-Z][a-z]+ \d{1,2}, \d{4})\s+)+", "", nm.strip()).rstrip("*").strip()
        rows.append({"name": name, "offered_shares": _int(sh)})
    total = sum(r["offered_shares"] for r in rows)
    return [_rec(doc, pdf, "selling_shareholders", rows, "table", "OFFER", page,
                 "Approvals from the Selling Shareholders … " + "; ".join(f"{r['name']} {r['offered_shares']:,}"
                                                                         for r in rows[:3]),
                 "other_regulatory_disclosures", method=ExtractionMethod.TABLE,
                 note=f"{len(rows)} selling shareholders, {total:,} offered shares in total.")]


def _directors(doc, pdf, s, issues):
    if not s:
        return []
    rows = [{"name": n.strip(), "designation": d.strip()}
            for n, d in re.findall(r"\d\. ([A-Z][A-Za-z’ .]+?) Designation: (.+?) Address", s.text)]
    if not rows:
        issues.append({"field": "directors", "issue": "board table not matched"})
        return []
    hit = s.search(r"our Board has (\w+) Directors")
    page = hit[1] if hit else s.pages[0]
    return [_rec(doc, pdf, "directors", rows, "table", "OFFER", page, hit[0].group(0) if hit else rows[0]["name"],
                 "our_management", method=ExtractionMethod.TABLE)]


def _litigation(doc, pdf, s, issues):
    if not s:
        return []
    hit = s.search(r"Against our Company (\w+) (\w+) (\w+) (N\.A\.|\w+) (\d+#?|Nil) ([\d.,]+|Nil)")
    if not hit:
        issues.append({"field": "outstanding_litigation_summary", "issue": "litigation summary table not found"})
        return []
    m, page = hit
    crim, tax, stat, _disc, civil, amt = m.groups()
    rows = [{"party": "Company (against)", "criminal": crim, "tax": tax, "statutory_regulatory": stat,
             "material_civil": civil.rstrip("#"), "amount_inr_million": amt}]
    d = s.search(r"Against our Directors (\w+) (\w+) (\w+) (N\.A\.|\w+) (\d+#?|Nil) ([\d.,]+|Nil)")
    if d:
        rows.append({"party": "Directors (against)", "criminal": d[0].group(1), "tax": d[0].group(2),
                     "statutory_regulatory": d[0].group(3), "material_civil": d[0].group(5).rstrip("#"),
                     "amount_inr_million": d[0].group(6)})
    return [_rec(doc, pdf, "outstanding_litigation_summary", rows, "table", "AS_OF", page, m.group(0), "risk_factors",
                 method=ExtractionMethod.TABLE, note="Summary table in Risk Factors; details in Outstanding Litigation.")]


def _contingent(doc, pdf, s, issues):
    if not s:
        return []
    hit = s.search(r"\(in ₹ millions?\) Particulars Amount as on (\w+ \d{1,2}, \d{4}) (.+?) Total ([\d,]+\.\d{2})")
    if not hit:
        issues.append({"field": "contingent_liabilities", "issue": "contingent liabilities table not found"})
        return []
    m, page = hit
    total = parse_number(m.group(3))
    return [_rec(doc, pdf, "contingent_liabilities", [{"as_of": str(parse_date(m.group(1))), "items": m.group(2),
                                                        "total_inr_million": str(total)}], "table", "AS_OF", page,
                 m.group(0), "contingent_liabilities_summary", method=ExtractionMethod.TABLE,
                 note="Excludes unprovided disputed dues listed below the table.")]


def _lockin(doc, pdf, s, issues):
    """Six-month lock-in of pre-offer capital (ICDR Reg 17) and holders exempted from it (e.g. AIFs, Reg 17(c))."""
    if not s:
        return []
    hit = s.search(r"The entire pre-Offer Equity Share capital of our Company held by persons other than our Promoters,? "
                   r"shall.{0,120}?locked in for a period of six months from the date of Allotment[^.]*")
    if not hit:
        issues.append({"field": "locked_in_shares_post", "issue": "pre-offer lock-in statement not found"})
        return []
    m, page = hit
    out = [_rec(doc, pdf, "_lockin_statement", "pre-offer capital locked in for six months from allotment", None,
                "OFFER", page, m.group(0), "capital_structure")]
    exempt = []
    ex = re.search(r"other than the Equity Shares held by (.+?) all of which are SEBI registered AIFs", m.group(0))
    if ex:
        names = [n.strip() for n in re.split(r",\s*(?:and\s+)?|\s+and\s+", ex.group(1)) if n.strip()]
        for n in names:
            pat = r"\W+".join(re.findall(r"[A-Za-z0-9]+", n))  # tolerant of dash and spacing variants
            h = s.search(pat + r" ([\d,]{5,}) [\d.]+")
            if h:
                exempt.append({"holder": n, "shares": _int(h[0].group(1)), "pdf_page": h[1]})
            else:
                issues.append({"field": "_lockin_exempt", "issue": f"holding not found for {n}"})
        out.append(_rec(doc, pdf, "_lockin_exempt", exempt, "table", "OFFER", page, m.group(0)[-200:],
                        "capital_structure", method=ExtractionMethod.TABLE,
                        note="Pre-offer holders exempt from the six-month lock-in (SEBI-registered AIFs, ICDR Reg 17(c))."))
    return out


def _shareholder_reservation(doc, pdf, s, issues):
    """The Offer table lists every reservation portion; if it names none for shareholders, that portion is zero."""
    if not s:
        return []
    hit = s.search(r"The Offer comprises:.{0,400}?(?:which includes:)?.{0,200}?Employee Reservation Portion")
    if not hit:
        return []
    if re.search(r"Shareholder(s)? Reservation Portion", s.text, re.IGNORECASE):
        return []
    m, page = hit
    return [_rec(doc, pdf, "shares_shareholder_reservation", 0, "shares", "OFFER", page, m.group(0)[:200], "the_offer",
                 raw="not listed", note="The Offer table lists an employee reservation but no shareholder reservation.")]
