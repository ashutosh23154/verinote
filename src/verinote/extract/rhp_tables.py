"""Deterministic extraction of RHP tables into ExtractedFieldRecords (config: config/extraction/rhp_tables.yaml).

Rules this module enforces:
- The unit comes from the table caption or the row's unit column, never from a number's size (rule 3).
- Periods come from the table header (column layout) or row labels (row layout), never assumed.
- Each record keeps the raw cell text, caption unit, PDF and printed page, the row text as quote and the cell's
  bounding box. ₹ amounts are normalised to ₹ crore with exact Decimal arithmetic.
- A configured row that is not found produces no record; reconciliation reports the field as MISSING.
"""

from __future__ import annotations

import re
from decimal import Decimal
from functools import cache
from pathlib import Path
from typing import Any

import pymupdf
import yaml

from ..models import (
    Citation,
    Criticality,
    DocumentRecord,
    ExtractedFieldRecord,
    ExtractionMethod,
    ValidationStatus,
)
from ..parse.numbers import CRORE, caption_unit, parse_number
from ..parse.pdf import ParsedPdf
from ..parse.sections import Section
from ..paths import CONFIG_DIR
from .layout import Row, page_rows

TABLE_CONF = Decimal("0.97")  # text-layer table cell, unit from caption, period from header
_MONTHS = {"january": "JAN", "february": "FEB", "march": "MAR", "april": "APR", "may": "MAY", "june": "JUN",
           "july": "JUL", "august": "AUG", "september": "SEP", "october": "OCT", "november": "NOV",
           "december": "DEC"}
_DATE = re.compile(r"(january|february|march|april|may|june|july|august|september|october|november|december)"
                   r"\s+\d{1,2},?\s*(\d{4})?", re.IGNORECASE)


@cache
def table_specs() -> list[dict[str, Any]]:
    return yaml.safe_load((CONFIG_DIR / "extraction" / "rhp_tables.yaml").read_text(encoding="utf-8"))["tables"]


def period_label(month: str, year: int) -> str:
    """Fiscal years end in March in Indian RHPs: 'March 31, 2026' → FY2026; other month ends → STUB_<MON><YEAR>."""
    mon = _MONTHS[month.lower()]
    return f"FY{year}" if mon == "MAR" else f"STUB_{mon}{year}"


def header_periods(rows: list[Row], n_hint: int) -> list[str]:
    """Read period columns from the header rows above the first data row.

    Years are ordered by their x-position (header years often sit on two visual lines, e.g. the stub year below
    'ended June 30,'). If the header names a non-March month end before 'March', the left-most year is that stub
    period and the rest are fiscal years ending in March.
    """
    months: list[str] = []
    years: list[tuple[float, int]] = []
    for r in rows:
        is_header_numeric = r.cells and all(re.fullmatch(r"\d{4}#?", c) for c in r.values)
        if len(r.cells) >= 2 and not is_header_numeric:
            break  # first data row
        if len(r.label) <= 160:
            months += [m.group(1) for m in _DATE.finditer(r.label)]
        if len(r.label) > 40:
            continue  # a sentence or long caption above the table: its years are not column headers
        for c in r.cells:
            if re.fullmatch(r"\d{4}#?", c.text):
                years.append((c.bbox[0], int(c.text.rstrip("#"))))
    if not years:
        return []
    ys = [y for _, y in sorted(years)]
    stub_months = [m for m in months if m.lower() != "march"]
    has_march = any(m.lower() == "march" for m in months)
    repeated_first = len(ys) > 1 and ys[0] == ys[1]
    if stub_months and (has_march or repeated_first):
        # the left-most column is the stub period (Indian RHP convention: latest period first)
        return ([period_label(stub_months[0], ys[0])] + [f"FY{y}" for y in ys[1:]])[:n_hint]
    return [f"FY{y}" for y in ys][:n_hint]


def _find_table_pages(pdf: ParsedPdf, section: Section, title: str) -> int | None:
    pat = re.compile(title, re.IGNORECASE)
    for p in section.pages():
        if pat.search(re.sub(r"\s+", " ", pdf.page(p).text)):
            return p
    return None


_ROW_UNIT = re.compile(r"₹\s*(million|crore|lakh)s?\b", re.IGNORECASE)


def _unit_of(text: str) -> tuple[str, Decimal] | None:
    """Unit from a caption ('(in ₹ million)') or a table's unit column ('₹ million')."""
    u = caption_unit(text)
    if u:
        return u
    m = _ROW_UNIT.search(text)
    return caption_unit(f"in ₹ {m.group(1)}") if m else None


def _norm(raw: str, unit_name: str | None, multiplier: Decimal | None) -> tuple[Any, str | None]:
    v = parse_number(raw.rstrip("*#"))
    if v is None:
        return None, None
    if multiplier is not None:
        return v * multiplier / CRORE, "INR_crore"
    return v, unit_name


def _record(doc: DocumentRecord, pdf: ParsedPdf, field: str, value: Any, unit: str | None, period: str, row: Row,
            cell_idx: int | None, raw: str, raw_unit: str | None, section: str, note: str | None = None,
            method: ExtractionMethod = ExtractionMethod.TABLE) -> ExtractedFieldRecord:
    printed = pdf.page(row.pdf_page).printed_label
    bbox = row.cells[cell_idx].bbox if cell_idx is not None else row.bbox
    cit = Citation(doc_id=doc.doc_id, source_file=doc.file_name, pdf_page=row.pdf_page, printed_page=printed,
                   section=section, quote=row.text()[:300], bbox=bbox)
    return ExtractedFieldRecord(
        field_name=field, value=value, unit=unit, period=period, source_file=doc.file_name,
        page_or_section=f"p. {printed}" if printed else f"PDF p. {row.pdf_page}", confidence=TABLE_CONF,
        validation_status=ValidationStatus.NEEDS_REVIEW, criticality=Criticality.NON_CRITICAL, raw_value=raw,
        raw_unit=raw_unit, method=method, citation=cit, source_tier=doc.source_tier, note=note)


def extract_table(doc: DocumentRecord, pdf: ParsedPdf, sections: dict[str, Section], spec: dict[str, Any],
                  issues: list[dict[str, Any]]) -> list[ExtractedFieldRecord]:
    sec = sections.get(spec["section"])
    if sec is None:
        issues.append({"table": spec["id"], "issue": f"section {spec['section']} not in section map"})
        return []
    start = _find_table_pages(pdf, sec, spec["title"])
    if start is None:
        issues.append({"table": spec["id"], "issue": "table title not found", "section": spec["section"]})
        return []
    pages = range(start, min(start + spec.get("continue_pages", 0), sec.end_pdf) + 1)
    with pymupdf.open(pdf.path) as d:
        rows_by_page = {p: page_rows(d, p) for p in pages}
    all_rows = [r for p in pages for r in rows_by_page[p]]
    # Start at the table's title row: another table may precede it on the same page.
    title_rx = re.compile(spec["title"], re.IGNORECASE)
    t_idx = next((i for i, r in enumerate(all_rows) if title_rx.search(r.text())), 0)
    all_rows = all_rows[t_idx:]
    caption = _unit_of(re.sub(r"\s+", " ", pdf.page(start).text)) if spec["layout"] != "period_rows" else None
    raw_unit = caption[0] if caption else None
    mult = caption[1] if caption else None
    out: list[ExtractedFieldRecord] = []
    layout = spec["layout"]

    if layout == "period_columns":
        periods = header_periods(rows_by_page[start], 4)
        if not periods:
            issues.append({"table": spec["id"], "issue": "period header not recognised"})
            return []
        n = len(periods)
        found: dict[str, dict[str, tuple[Any, Row, int, str]]] = {}
        for field, pat in spec["rows"].items():
            rx = re.compile(pat, re.IGNORECASE)
            row = next((r for r in all_rows if len(r.cells) >= n and rx.search(r.label.strip())), None)
            if row is None:
                issues.append({"table": spec["id"], "issue": "row not found", "field": field})
                continue
            cells = row.cells[-n:]
            row_unit = _unit_of(row.label) or (("percent", None) if re.search(r"\s%(\s|$)", row.label) else None)
            r_unit_name, r_mult = (row_unit if row_unit else (raw_unit, mult))
            if r_unit_name == "percent":
                r_mult = None
            for i, (per, cell) in enumerate(zip(periods, cells)):
                val, unit = _norm(cell.text, r_unit_name, r_mult)
                if val is None and cell.text.strip() not in {"-", "–"}:
                    continue
                if val is None:
                    val, unit = Decimal(0), ("INR_crore" if r_mult else r_unit_name)
                idx = len(row.cells) - n + i
                found.setdefault(field, {})[per] = (val, row, idx, cell.text)
                if not field.startswith("_"):
                    out.append(_record(doc, pdf, field, val, unit, per, row, idx, cell.text, r_unit_name,
                                       spec["section"]))
        for field, d in (spec.get("derived") or {}).items():
            parts = d["sum"]
            for per in periods:
                if all(per in found.get(p, {}) for p in parts):
                    val = sum((found[p][per][0] for p in parts), Decimal(0))
                    raws = " + ".join(found[p][per][3] for p in parts)
                    row = found[parts[0]][per][1]
                    rec = _record(doc, pdf, field, val, "INR_crore" if mult else raw_unit, per, row, None, raws,
                                  raw_unit, spec["section"], note=d.get("note"), method=ExtractionMethod.DERIVED)
                    rec.citation.quote = "; ".join(found[p][per][1].text()[:140] for p in parts)
                    out.append(rec)

    elif layout == "period_rows":
        cols = spec["columns"]
        for r in all_rows:
            m = _DATE.search(r.label)
            if m and len(r.cells) >= 1 and len(r.label) <= 40:
                first = 0
                if m.group(2):
                    year = int(m.group(2))
                elif re.fullmatch(r"\d{4}", r.cells[0].text):
                    year, first = int(r.cells[0].text), 1  # year printed in its own cell
                else:
                    continue
                per = period_label(m.group(1), year)
                # the next len(cols) cells are the columns; a trailing weight column is ignored
                for i, field in enumerate(cols):
                    ci = first + i
                    if ci >= len(r.cells):
                        break
                    val, unit = _norm(r.cells[ci].text, spec.get("unit"), None)
                    if val is None:
                        continue
                    out.append(_record(doc, pdf, field, val, spec.get("unit"), per, r, ci, r.cells[ci].text,
                                       spec.get("unit"), spec["section"],
                                       note="Not annualised" if per.startswith("STUB") else None))
            elif spec.get("weighted_average") and r.label.lower().startswith("weighted average") and r.cells:
                val, unit = _norm(r.cells[0].text, spec.get("unit"), None)
                if val is not None:
                    out.append(_record(doc, pdf, spec["weighted_average"], val, spec.get("unit"), "OFFER", r, 0,
                                       r.cells[0].text, spec.get("unit"), spec["section"]))
        # Stop at the first block: later rows with dates belong to other tables (e.g. NAV after RoNW).
        seen: set[tuple[str, str]] = set()
        dedup = []
        for rec in out:
            k = (rec.field_name, rec.period)
            if k not in seen:
                seen.add(k)
                dedup.append(rec)
        out = dedup

    elif layout == "kv":
        for field, pat in spec["rows"].items():
            rx = re.compile(pat, re.IGNORECASE)
            row = next((r for r in all_rows if r.cells and rx.search(r.label.strip())), None)
            if row is None:
                issues.append({"table": spec["id"], "issue": "row not found", "field": field})
                continue
            val, unit = _norm(row.cells[0].text, spec.get("unit"), None)
            if val is not None:
                out.append(_record(doc, pdf, field, val, spec.get("unit"), "AS_OF", row, 0, row.cells[0].text,
                                   spec.get("unit"), spec["section"]))
    return out


def extract_rhp_tables(doc: DocumentRecord, pdf: ParsedPdf, sections: dict[str, Section]
                       ) -> tuple[list[ExtractedFieldRecord], list[dict[str, Any]]]:
    issues: list[dict[str, Any]] = []
    out: list[ExtractedFieldRecord] = []
    for spec in table_specs():
        out += extract_table(doc, pdf, sections, spec, issues)
    return out, issues


def _unused(_: Path) -> None:  # keep Path import for type hints in callers
    return None
