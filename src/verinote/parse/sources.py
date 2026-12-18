"""Parsers for the short source documents: anchor letter, NSE pages, price-band ads, rating, CME deck, policy.

Each parser returns ExtractedFieldRecord candidates with a citation (file, PDF page, printed label, verbatim quote),
the raw value and caption unit, the extraction method and a confidence. Nothing here picks between sources: that
is reconciliation's job (M2). Values are exact Decimals; amounts are normalised to ₹ crore with the raw kept.
"""

from __future__ import annotations

import bisect
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from ..models import (
    Citation,
    Criticality,
    DocumentRecord,
    ExtractedFieldRecord,
    ExtractionMethod,
    ValidationStatus,
)
from .numbers import CRORE, MILLION, fix_rupee, parse_date, parse_number
from .pdf import ParsedPdf, normalise_ws

TEXT_LAYER_CONF = Decimal("0.95")
REGEX_TEXT_CONF = Decimal("0.92")


# ---------------------------------------------------------------- shared helpers


@dataclass
class PageIndex:
    """Whitespace-normalised text of all pages with offsets, so a regex match maps back to its page."""

    pdf: ParsedPdf
    text: str = ""
    starts: list[int] = field(default_factory=list)

    def __post_init__(self) -> None:
        parts, pos = [], 0
        for p in self.pdf.pages:
            t = normalise_ws(fix_rupee(p.text) if p.source == "ocr" else p.text)
            self.starts.append(pos)
            parts.append(t)
            pos += len(t) + 1
        self.text = " ".join(parts)

    def page_of(self, offset: int) -> int:
        return bisect.bisect_right(self.starts, offset)  # 1-based pdf page

    def search(self, pattern: str, flags: int = re.IGNORECASE) -> tuple[re.Match[str], int] | None:
        m = re.search(pattern, self.text, flags)
        return (m, self.page_of(m.start())) if m else None

    def finditer(self, pattern: str, flags: int = re.IGNORECASE):
        for m in re.finditer(pattern, self.text, flags):
            yield m, self.page_of(m.start())


def ocr_confidence(pdf: ParsedPdf, pdf_page: int, raw_tokens: list[str]) -> Decimal:
    """Lowest OCR word confidence among the words carrying the value's digits (0-1)."""
    page = pdf.page(pdf_page)
    if page.source != "ocr" or not page.words:
        return TEXT_LAYER_CONF
    confs = []
    for tok in (t for raw in raw_tokens for t in raw.split()):
        digits = re.sub(r"[^\d]", "", tok)
        if not digits:
            continue
        for w in page.words:
            if digits and digits in re.sub(r"[^\d]", "", w.text) and w.conf is not None:
                confs.append(w.conf)
                break
    if not confs:
        return Decimal("0.5")
    return (Decimal(str(min(confs))) / 100).quantize(Decimal("0.01"))


def record(doc: DocumentRecord, pdf: ParsedPdf | None, field_name: str, value: Any, *, unit: str | None,
           period: str, pdf_page: int | None, quote: str, method: ExtractionMethod, confidence: Decimal,
           raw_value: str | None = None, raw_unit: str | None = None, note: str | None = None,
           section: str | None = None) -> ExtractedFieldRecord:
    label = pdf.label(pdf_page) if (pdf and pdf_page) else None
    printed = label if (pdf and pdf_page and pdf.page(pdf_page).printed_label) else None
    cit = Citation(doc_id=doc.doc_id, source_file=doc.file_name, pdf_page=pdf_page, printed_page=printed,
                   section=section, quote=quote[:300])
    where = f"p. {printed}" if printed else (f"PDF p. {pdf_page}" if pdf_page else (section or ""))
    return ExtractedFieldRecord(
        field_name=field_name, value=value, unit=unit, period=period, source_file=doc.file_name,
        page_or_section=where, confidence=confidence, validation_status=ValidationStatus.NEEDS_REVIEW,
        criticality=Criticality.NON_CRITICAL, raw_value=raw_value, raw_unit=raw_unit, method=method,
        citation=cit, source_tier=doc.source_tier, note=note,
    )


def _num_rec(doc, pdf, idx: PageIndex, field_name: str, pattern: str, *, unit: str, period: str = "OFFER",
             group: int = 1, multiplier: Decimal | None = None, raw_unit: str | None = None,
             as_int: bool = False, note: str | None = None) -> ExtractedFieldRecord | None:
    hit = idx.search(pattern)
    if not hit:
        return None
    m, page = hit
    raw = m.group(group)
    val = parse_number(raw)
    if val is None:
        return None
    if multiplier is not None:
        val = val * multiplier / CRORE
    if as_int:
        val = int(val)
    method = ExtractionMethod.OCR if pdf.page(page).source == "ocr" else ExtractionMethod.TEXT_PATTERN
    conf = ocr_confidence(pdf, page, [raw]) if method == ExtractionMethod.OCR else REGEX_TEXT_CONF
    return record(doc, pdf, field_name, val, unit=unit, period=period, pdf_page=page, quote=m.group(0),
                  method=method, confidence=conf, raw_value=raw, raw_unit=raw_unit, note=note)


def _text_rec(doc, pdf, idx: PageIndex, field_name: str, pattern: str, *, group: int = 1, period: str = "OFFER",
              transform=None) -> ExtractedFieldRecord | None:
    hit = idx.search(pattern)
    if not hit:
        return None
    m, page = hit
    raw = m.group(group).strip()
    val = transform(raw) if transform else raw
    if val is None:
        return None
    method = ExtractionMethod.OCR if pdf.page(page).source == "ocr" else ExtractionMethod.TEXT_PATTERN
    conf = ocr_confidence(pdf, page, [raw]) if method == ExtractionMethod.OCR else REGEX_TEXT_CONF
    return record(doc, pdf, field_name, val, unit=None, period=period, pdf_page=page, quote=m.group(0),
                  method=method, confidence=conf, raw_value=raw)


def _keep(*recs: ExtractedFieldRecord | None) -> list[ExtractedFieldRecord]:
    return [r for r in recs if r is not None]


# ---------------------------------------------------------------- anchor allocation letter

_ROW_START = re.compile(r"^(\d{1,3})\.\s*(.*)$")
_SHARES = re.compile(r"^\d{1,3}(?:,\d{2,3})*$")
_PCT = re.compile(r"^\d{1,3}\.\d{2}%$")
_PRICE = re.compile(r"^\d[\d,]*\.\d{2}$")
_TABLE_KIND = [("Name of the Anchor Investor", "all"), ("Name of the Mutual Fund", "mutual_fund"),
               ("Name of the Life Insurance", "insurance")]


@dataclass
class AnchorRow:
    table: str
    sr: int
    investor: str
    shares: int
    pct_of_anchor: Decimal
    price: Decimal
    amount_inr: Decimal
    pdf_page: int

    @property
    def amount_check_ok(self) -> bool:
        return Decimal(self.shares) * self.price == self.amount_inr


def parse_anchor_rows(pdf: ParsedPdf) -> tuple[list[AnchorRow], dict[str, dict[str, Any]]]:
    """All rows of the three tables (all anchors, MF schemes, life insurers) plus each table's TOTAL row."""
    rows: list[AnchorRow] = []
    totals: dict[str, dict[str, Any]] = {}
    kind: str | None = None
    cur: dict[str, Any] | None = None
    in_total = False
    total_nums: list[str] = []

    def close_row() -> None:
        nonlocal cur
        if cur and len(cur["nums"]) >= 4 and kind:
            shares, pct, price, amount = cur["nums"][:4]
            rows.append(AnchorRow(kind, cur["sr"], normalise_ws(" ".join(cur["name"])), int(parse_number(shares)),
                                  parse_number(pct), parse_number(price), parse_number(amount), cur["page"]))
        cur = None

    for page in pdf.pages:
        for raw in page.text.splitlines():
            line = raw.strip()
            if not line:
                continue
            for marker, k in _TABLE_KIND:
                if marker.lower() in line.lower():
                    close_row()
                    kind = k
            if line.upper() == "TOTAL":
                close_row()
                in_total, total_nums = True, []
                continue
            if in_total:
                if _SHARES.match(line) or _PCT.match(line) or _PRICE.match(line):
                    total_nums.append(line)
                    if len(total_nums) == 3 and kind:
                        totals[kind] = {"shares": int(parse_number(total_nums[0])),
                                        "pct": parse_number(total_nums[1]),
                                        "amount_inr": parse_number(total_nums[2]), "pdf_page": page.pdf_page}
                        in_total = False
                continue
            m = _ROW_START.match(line)
            if m and kind and (cur is None or len(cur["nums"]) >= 4):
                close_row()
                cur = {"sr": int(m.group(1)), "name": [m.group(2)] if m.group(2) else [], "nums": [],
                       "page": page.pdf_page}
                continue
            if cur is not None:
                if _SHARES.match(line) and not cur["nums"]:
                    cur["nums"].append(line)
                elif cur["nums"] and (_PCT.match(line) or _PRICE.match(line)):
                    cur["nums"].append(line)
                    if len(cur["nums"]) == 4:
                        close_row()
                elif not cur["nums"] and len(cur["name"]) < 8:
                    cur["name"].append(line)
    close_row()
    return rows, totals


_FUND_HOUSES = ["SBI", "ICICI PRUDENTIAL", "HDFC", "KOTAK", "NIPPON", "ADITYA BIRLA", "AXIS", "MIRAE", "HELIOS",
                "WHITEOAK", "CANARA ROBECO", "TATA", "GOLDMAN SACHS", "BLACKROCK", "ARANDA", "ASHOKA",
                "PUBLIC SECTOR PENSION", "TITANIUM"]


def fund_house(name: str) -> str:
    up = name.upper()
    for fh in _FUND_HOUSES:
        if up.startswith(fh) or f" {fh} " in f" {up} ":
            return fh.title()
    return " ".join(name.split()[:2]).title()


def parse_anchor(doc: DocumentRecord, pdf: ParsedPdf) -> tuple[list[ExtractedFieldRecord], dict[str, Any]]:
    idx = PageIndex(pdf)
    out = _keep(
        _num_rec(doc, pdf, idx, "anchor_total_shares",
                 r"allocation of ([\d,]+) Equity Shares in aggregate, to Anchor Investors", unit="shares", as_int=True),
        _num_rec(doc, pdf, idx, "anchor_allocation_price",
                 r"Anchor Investor Allocation Price of ₹\s?([\d,]+\.\d{2})", unit="INR"),
    )
    rows, totals = parse_anchor_rows(pdf)
    main = [r for r in rows if r.table == "all"]
    key = lambda name: re.sub(r"\s+", "", name).upper()
    mf_names = {key(r.investor) for r in rows if r.table == "mutual_fund"}
    ins_names = {key(r.investor) for r in rows if r.table == "insurance"}
    table = []
    for r in main:
        nm = key(r.investor)
        category = "mutual_fund" if nm in mf_names else "insurance" if nm in ins_names else "other"
        table.append({"investor": r.investor, "fund_house": fund_house(r.investor), "category": category,
                      "category_basis": "listed in issuer's MF / insurance sub-table" if category != "other"
                      else "not in MF or insurance sub-tables", "shares": r.shares, "pct_of_anchor": r.pct_of_anchor,
                      "price": r.price, "amount_inr": r.amount_inr, "pdf_page": r.pdf_page,
                      "amount_check_ok": r.amount_check_ok})
    if main:
        out.append(record(doc, pdf, "anchor_allocations", table, unit="table", period="OFFER", pdf_page=main[0].pdf_page,
                          quote=f"{len(main)} anchor investors; first: {main[0].investor}",
                          method=ExtractionMethod.TABLE, confidence=TEXT_LAYER_CONF,
                          note=f"Rows on PDF pp. {main[0].pdf_page}-{main[-1].pdf_page}; {len(main)} investors, "
                               f"{sum(r.shares for r in main):,} shares, ₹{sum((r.amount_inr for r in main), Decimal(0)):,} "
                               f"in total (issuer TOTAL row: {totals.get('all', {}).get('shares', 0):,} shares); "
                               f"mutual funds {totals.get('mutual_fund', {}).get('shares', 0):,} shares; "
                               f"life insurers {totals.get('insurance', {}).get('shares', 0):,} shares."))
    # Issuer-stated sub-totals: authoritative for domestic MF participation (no name heuristics needed).
    summary = {}
    for m, page in idx.finditer(r"([\d,]+) Equity Shares \(i\.e\. ([\d.]+)% of the total allocation to Anchor "
                                r"Investors\) were allocated to (\d+) (domestic Mutual Funds|Life Insurance Companies)"
                                r"[^.]*?(\d+) schemes"):
        key = "mutual_fund" if "Mutual" in m.group(4) else "insurance"
        summary[key] = {"shares": int(parse_number(m.group(1))), "pct": parse_number(m.group(2)),
                        "institutions": int(m.group(3)), "schemes": int(m.group(5)), "pdf_page": page,
                        "quote": m.group(0)}
        fname = "anchor_mf_summary" if key == "mutual_fund" else "anchor_insurance_summary"
        out.append(record(doc, pdf, fname, [{k: v for k, v in summary[key].items() if k != "quote"}], unit="table", period="OFFER",
                          pdf_page=page, quote=m.group(0), method=ExtractionMethod.TEXT_PATTERN,
                          confidence=REGEX_TEXT_CONF))
    checks = {
        "rows": len(main),
        "sum_shares": sum(r.shares for r in main),
        "sum_amount_inr": sum((r.amount_inr for r in main), Decimal(0)),
        "row_amount_mismatches": [r.sr for r in main if not r.amount_check_ok],
        "totals": totals,
        "summary": summary,
        "sub_table_sums": {k: sum(r.shares for r in rows if r.table == k) for k in ("mutual_fund", "insurance")},
    }
    return out, checks


# ---------------------------------------------------------------- NSE issue information (snapshot) and post-anchor


def _nse_date(raw: str) -> date | None:
    return parse_date(raw)


def parse_nse_issue_info(doc: DocumentRecord, pdf: ParsedPdf) -> list[ExtractedFieldRecord]:
    idx = PageIndex(pdf)
    snap = f"Snapshot retrieved {doc.retrieval_timestamp.isoformat()}" if doc.retrieval_timestamp else \
        "Snapshot without retrieval timestamp"
    recs = _keep(
        _text_rec(doc, pdf, idx, "nse_symbol", r"\bSymbol (\w+) Issue Period"),
        _text_rec(doc, pdf, idx, "issue_open_date", r"Issue Period (\d{2}-\w{3}-\d{4}) to", transform=_nse_date),
        _text_rec(doc, pdf, idx, "issue_close_date", r"Issue Period \d{2}-\w{3}-\d{4} to (\d{2}-\w{3}-\d{4})",
                  transform=_nse_date),
        _num_rec(doc, pdf, idx, "ofs_shares", r"Offer for Sale of up to ([\d,]+) Equity Shares", unit="shares",
                 as_int=True),
        _num_rec(doc, pdf, idx, "shares_employee_reservation", r"Employee Reservation Portion of up to ([\d,]+)",
                 unit="shares", as_int=True),
        _num_rec(doc, pdf, idx, "shares_anchor", r"Anchor reservation portion of ([\d,]+)", unit="shares", as_int=True),
        _num_rec(doc, pdf, idx, "price_band_lower", r"Price Range Rs\. ([\d,.]+) to Rs\.", unit="INR"),
        _num_rec(doc, pdf, idx, "price_band_upper", r"Price Range Rs\. [\d,.]+ to Rs\. ([\d,.]+)", unit="INR"),
        _num_rec(doc, pdf, idx, "employee_discount", r"Discount Rs\. ([\d,.]+) per equity share", unit="INR"),
        _num_rec(doc, pdf, idx, "face_value", r"Face Value Rs\. ([\d,.]+) per Equity Share", unit="INR"),
        _num_rec(doc, pdf, idx, "lot_size", r"Bid Lot ([\d,]+) Equity Shares", unit="shares", as_int=True),
        _num_rec(doc, pdf, idx, "max_bid_qty_qib", r"Maximum Bid Quantity for QIB Investors \"?([\d,]+) Equity",
                 unit="shares", as_int=True),
        _text_rec(doc, pdf, idx, "lead_managers", r"Book Running Lead Managers (.+?) Sponsor Bank",
                  transform=lambda s: [x.strip() for x in re.split(r",| and ", s) if x.strip()]),
        _text_rec(doc, pdf, idx, "registrar", r"Name of the Registrar (.+?) Address of the Registrar"),
    )
    for r in recs:
        r.note = snap
    return recs


def parse_post_anchor(doc: DocumentRecord, pdf: ParsedPdf) -> list[ExtractedFieldRecord]:
    idx = PageIndex(pdf)
    return _keep(
        _num_rec(doc, pdf, idx, "shares_qib_net", r"QIB Not more than ([\d,]+) Equity Shares \(Excluding Anchor",
                 unit="shares", as_int=True),
        _num_rec(doc, pdf, idx, "shares_anchor", r"Excluding Anchor portion of ([\d,]+) Equity Shares", unit="shares",
                 as_int=True),
        _num_rec(doc, pdf, idx, "shares_nib_above_10l", r"NIB \(Above 10 Lakhs\) ([\d,]+) Equity", unit="shares",
                 as_int=True),
        _num_rec(doc, pdf, idx, "shares_nib_2l_to_10l", r"NIB \(between [^)]*\) ([\d,]+) Equity", unit="shares",
                 as_int=True),
        _num_rec(doc, pdf, idx, "shares_retail", r"Retail Not less than ([\d,]+) Equity", unit="shares", as_int=True),
        _num_rec(doc, pdf, idx, "shares_employee_reservation", r"Eligible Employee Up to ([\d,]+) Equity",
                 unit="shares", as_int=True),
        _num_rec(doc, pdf, idx, "max_bid_qty_qib", r"Category Max Quantity\* Max Value\* QIB ([\d,]+) Equity shares",
                 unit="shares", as_int=True),
        _num_rec(doc, pdf, idx, "max_bid_value_qib",
                 r"Category Max Quantity\* Max Value\* QIB [\d,]+ Equity shares Rs\. ([\d,]+)", unit="INR_crore",
                 multiplier=Decimal(1), raw_unit="INR"),
        _num_rec(doc, pdf, idx, "lot_size", r"Lot size (\d+) Equity shares", unit="shares", as_int=True),
        _num_rec(doc, pdf, idx, "price_band_lower", r"Price Range Rs\. ([\d,.]+) to Rs\.", unit="INR"),
        _num_rec(doc, pdf, idx, "price_band_upper", r"Price Range Rs\. [\d,.]+ to Rs\. ([\d,.]+)", unit="INR"),
        _num_rec(doc, pdf, idx, "ofs_shares", r"Offer for Sale of up to ([\d,]+) Equity Shares", unit="shares",
                 as_int=True),
    )


# ---------------------------------------------------------------- price-band advertisement (OCR)


def _ad_date(raw: str) -> date | None:
    return parse_date(raw)


def parse_price_band_ad(doc: DocumentRecord, pdf: ParsedPdf) -> list[ExtractedFieldRecord]:
    idx = PageIndex(pdf)
    recs = _keep(
        _num_rec(doc, pdf, idx, "price_band_lower", r"PRICE BAND: ₹\s?([\d,]+\.\d{2}) TO ₹\s?[\d,]+\.\d{2}", unit="INR"),
        _num_rec(doc, pdf, idx, "price_band_upper", r"PRICE BAND: ₹\s?[\d,]+\.\d{2} TO ₹\s?([\d,]+\.\d{2})", unit="INR"),
        _num_rec(doc, pdf, idx, "lot_size", r"BIDS CAN BE MADE FOR A MINIMUM OF (\d+) EQUITY SHARES", unit="shares",
                 as_int=True),
        _num_rec(doc, pdf, idx, "issuer_pe_reported_upper", r"AT THE UPPER END OF THE PRICE BAND IS ([\d.]+)", unit="x"),
        _num_rec(doc, pdf, idx, "issuer_pe_reported_lower", r"AT THE LOWER END OF THE PRICE BAND IS ([\d.]+) TIMES",
                 unit="x"),
        _num_rec(doc, pdf, idx, "industry_pe_average", r"PEER GROUP P/E RATIO OF ([\d.]+) TIMES", unit="x",
                 period="AS_OF"),
        _num_rec(doc, pdf, idx, "weighted_avg_ronw",
                 r"WEIGHTED AVERAGE RETURN ON NET WORTH FOR LAST THREE FISCAL YEARS IS ([\d.]+)%", unit="percent"),
        _num_rec(doc, pdf, idx, "reservation_pct_qib", r"QIB PORTION: NOT MORE THAN (\d+)%", unit="percent"),
        _num_rec(doc, pdf, idx, "reservation_pct_nib", r"NON-INSTITUTIONAL PORTION: NOT LESS THAN (\d+)%",
                 unit="percent"),
        _num_rec(doc, pdf, idx, "reservation_pct_retail", r"RETAIL PORTION: NOT LESS THAN (\d+)%", unit="percent"),
        _text_rec(doc, pdf, idx, "anchor_bid_date", r"ANCHOR INVESTOR BIDDING DATE : \w+, (\w+ \d{1,2}, \d{4})",
                  transform=_ad_date),
        _text_rec(doc, pdf, idx, "issue_open_date", r"OFFER OPENS ON : \w+, (\w+ \d{1,2}, \d{4})", transform=_ad_date),
        _text_rec(doc, pdf, idx, "issue_close_date", r"OFFER CLOSES ON : \w+, (\w+ \d{1,2}, \d{4})",
                  transform=_ad_date),
        _text_rec(doc, pdf, idx, "listing_exchanges", r"\(TO BE LISTED ON THE MAIN BOARD OF ([A-Z ]+?)\)",
                  transform=lambda s: [x.strip() for x in s.split(" AND ")]),
    )
    recs.extend(_ad_offer_table(doc, pdf, recs))
    return recs


_SHARES_TOKEN = re.compile(r"\b(\d{2}[ ,.]?\d{3}[ ,.]\d{3})\b")
_MN_TOKEN = re.compile(r"\b(\d{2}[ ,.]?\d{3}[.,]\d{2})\b")


def _norm_shares(tok: str) -> int | None:
    digits = re.sub(r"\D", "", tok)
    return int(digits) if len(digits) == 8 else None


def _norm_mn(tok: str) -> Decimal | None:
    digits = re.sub(r"\D", "", tok)
    return Decimal(digits) / 100 if len(digits) == 7 else None


def _ad_offer_table(doc: DocumentRecord, pdf: ParsedPdf, recs: list[ExtractedFieldRecord]) -> list[ExtractedFieldRecord]:
    """Post-offer shares and market cap from the ad's offer table (OCR).

    Collects candidate readings from the first pass and several high-resolution re-reads of the same line, then
    accepts only a (shares, floor mcap, cap mcap) combination satisfying the ad's own identities:
    shares × floor price = floor mcap and shares × cap price = cap mcap (₹ million, 2 dp). Without a unique
    consistent combination the first-pass values are returned as NEEDS_REVIEW with their low OCR confidence.
    """
    from .pdf import reread_line

    band = {r.field_name: r.value for r in recs if r.field_name in ("price_band_lower", "price_band_upper")}
    page = pdf.page(1)
    line_words = [w for w in page.words if w.text.lower().startswith("capitaliz")]
    if not line_words:
        return []
    def line_text(x) -> str:
        return normalise_ws(" ".join(y.text for y in page.words if abs(y.y0 - x.y0) < 4))

    # The table row (not the sentence introducing it): the line that carries the numbers.
    rows = [x for x in line_words if re.search(r"\d{3}[,.]\d", line_text(x))]
    if not rows:
        return []
    w = rows[0]
    first_pass = normalise_ws(" ".join(y.text for y in page.words if abs(y.y0 - w.y0) < 4))
    reads = [fix_rupee(first_pass)] + [normalise_ws(r) for r in reread_line(pdf.path, pdf.checksum, 1, w.y0, w.y1)]
    shares_c = {v for r in reads for t in _SHARES_TOKEN.findall(r) if (v := _norm_shares(t))}
    mn_c = {v for r in reads for t in _MN_TOKEN.findall(r) if (v := _norm_mn(t))}
    quote = f"Post-Offer market capitalization of the Company ... (OCR line, {len(reads)} reads)"
    note_ocr = "OCR of a numeric table line; candidates validated by the ad's own arithmetic"

    lo, hi = band.get("price_band_lower"), band.get("price_band_upper")
    solutions = []
    if isinstance(lo, Decimal) and isinstance(hi, Decimal):
        for sh in shares_c:
            m_lo = (Decimal(sh) * lo / MILLION).quantize(Decimal("0.01"))
            m_hi = (Decimal(sh) * hi / MILLION).quantize(Decimal("0.01"))
            if m_lo in mn_c and m_hi in mn_c:
                solutions.append((sh, m_lo, m_hi))
    if len(solutions) == 1:
        sh, m_lo, m_hi = solutions[0]
        conf = Decimal("0.95")
        note = f"{note_ocr}: unique consistent reading among {len(shares_c)} share and {len(mn_c)} amount candidates"
        vals = [("post_issue_shares", sh, "shares", None, None),
                ("market_cap_reported_lower", m_lo / 10, "INR_crore", f"{m_lo}", "INR_million"),
                ("market_cap_reported_upper", m_hi / 10, "INR_crore", f"{m_hi}", "INR_million")]
    else:
        conf = Decimal("0.40")
        note = (f"{note_ocr}: {len(solutions)} consistent readings found, so not resolved; verify on the page image")
        sh_first = next((_norm_shares(t) for t in _SHARES_TOKEN.findall(reads[0])), None)
        mns = [_norm_mn(t) for t in _MN_TOKEN.findall(reads[0])]
        vals = [("post_issue_shares", sh_first, "shares", None, None),
                ("market_cap_reported_lower", mns[0] / 10 if len(mns) > 0 and mns[0] else None, "INR_crore",
                 str(mns[0]) if mns else None, "INR_million"),
                ("market_cap_reported_upper", mns[1] / 10 if len(mns) > 1 and mns[1] else None, "INR_crore",
                 str(mns[1]) if len(mns) > 1 else None, "INR_million")]
    out = []
    for name, val, unit, raw, raw_unit in vals:
        if val is None:
            continue
        out.append(record(doc, pdf, name, val, unit=unit, period="OFFER", pdf_page=1, quote=quote,
                          method=ExtractionMethod.OCR, confidence=conf, raw_value=raw or str(val), raw_unit=raw_unit,
                          note=note))
    return out


# ---------------------------------------------------------------- rating rationale (restricted: facts only)


def parse_rating(doc: DocumentRecord, pdf: ParsedPdf) -> list[ExtractedFieldRecord]:
    idx = PageIndex(pdf)
    recs = _keep(
        _text_rec(doc, pdf, idx, "credit_rating_long_term", r"Long Term Rating (Crisil [A-D]{1,3}[+-]?)\s?/",
                  period="AS_OF"),
        _text_rec(doc, pdf, idx, "credit_rating_outlook", r"Long Term Rating Crisil [A-D]{1,3}[+-]?\s?/\s?(\w+)",
                  period="AS_OF"),
        _text_rec(doc, pdf, idx, "credit_rating_instrument", r"Total (Bank Loan Facilities) Rated", period="AS_OF",
                  transform=lambda s: "Bank loan facilities"),
        _text_rec(doc, pdf, idx, "credit_rating_date", r"^Rating Rationale (\w+ \d{1,2}, \d{4})", period="AS_OF",
                  transform=parse_date),
    )
    for r in recs:
        r.note = "Licensed document: fact cited, text not reproduced."
    return recs


# ---------------------------------------------------------------- CME summary (internal, pptx)


def parse_cme(doc: DocumentRecord, path: Path) -> list[ExtractedFieldRecord]:
    from pptx import Presentation

    prs = Presentation(str(path))
    texts: list[tuple[int, str]] = []
    for sno, slide in enumerate(prs.slides, start=1):
        for shape in slide.shapes:
            if shape.has_text_frame:
                texts.append((sno, normalise_ws(shape.text_frame.text)))
            if shape.has_table:
                for row in shape.table.rows:
                    texts.append((sno, " | ".join(normalise_ws(c.text) for c in row.cells)))
    recs: list[ExtractedFieldRecord] = []
    for sno, t in texts:
        m = re.search(r"Exposure as on (\w+ \d{1,2}, \d{4})\s*([\d,.]+)\s*Crore", t, re.IGNORECASE)
        if m:
            recs.append(record(doc, None, "cme_outstanding", parse_number(m.group(2)), unit="INR_crore",
                               period=f"AS_OF_{parse_date(m.group(1))}", pdf_page=None, quote=m.group(0),
                               method=ExtractionMethod.TEXT_PATTERN, confidence=TEXT_LAYER_CONF,
                               raw_value=m.group(2), raw_unit="INR_crore", section=f"slide {sno}"))
        m = re.search(r"Capital Market Exposure \| ([\d.]+)% of net worth \| ([\d.]+)% of net worth \| ([\d.]+)% of net worth",
                      t, re.IGNORECASE)
        if m:
            for name, g in (("cme_limit_regulatory_pct_of_net_worth", 1), ("cme_limit_internal_pct_of_net_worth", 2),
                            ("cme_utilisation_pct_of_net_worth", 3)):
                recs.append(record(doc, None, name, parse_number(m.group(g)), unit="percent", period="AS_OF",
                                   pdf_page=None, quote=m.group(0), method=ExtractionMethod.TABLE,
                                   confidence=TEXT_LAYER_CONF, raw_value=m.group(g), section=f"slide {sno}"))
    return recs


# ---------------------------------------------------------------- policy extract (internal, OCR): clause text


def policy_clause_text(pdf: ParsedPdf, printed_page: int, *, locate: str | None = None, row: str | None = None,
                       max_chars: int = 400) -> tuple[str | None, int | None]:
    """OCR'd wording of a clause, shown next to its rule at run time and never committed.

    Finds the sentence containing `locate` (a short generic phrase) on the clause's printed page; falls back to the
    text following the table row label. Returns (text, pdf_page); text is None if nothing matched.
    """
    pno = pdf.pdf_page_for_label(printed_page)
    if pno is None:
        return None, None
    text = normalise_ws(pdf.page(pno).text)
    low = text.lower()
    if locate:
        pos = low.find(locate.lower())
        if pos >= 0:
            # Sentence start: after the previous full stop, or the policy table's row label boundary.
            prev = max(text.rfind(". ", 0, pos), text.rfind("conditions ", 0, pos) + len("conditions") - 1
                       if text.rfind("conditions ", 0, pos) >= 0 else -1)
            start = prev + 2 if prev >= 0 else 0
            end = text.find(". ", pos)
            end = len(text) if end < 0 else end + 1
            return text[start:end][:max_chars].strip(), pno
    anchor = (row or "").split("–")[-1].strip().lower()[:25]
    pos = low.find(anchor) if anchor else -1
    if pos < 0:
        return None, pno
    return text[pos: pos + max_chars].strip(), pno
