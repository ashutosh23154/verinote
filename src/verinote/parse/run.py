"""Parse every ingested document into source candidates, the RHP section map and policy clause texts.

Writes into the run folder (gitignored):
  candidates.jsonl      one ExtractedFieldRecord per line (all sources; reconciliation happens in M2)
  sections.json         RHP section map with PDF and printed pages
  parse_report.json     per-document page counts, OCR pages, mean OCR confidence, printed-page offset, checks
  policy_clauses.json   clause id → OCR'd wording + page (internal: never committed, masked in demo mode)
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

from ..catalogue import load_policy
from ..ingest import document_path, load_manifest
from ..models import DocType, ExtractedFieldRecord
from .pdf import ParsedPdf, parse_pdf
from .sections import build_section_map, missing_required
from .sources import (
    parse_anchor,
    parse_cme,
    parse_nse_issue_info,
    parse_post_anchor,
    parse_price_band_ad,
    parse_rating,
    policy_clause_text,
)


def _json_default(o: Any) -> Any:
    if isinstance(o, Decimal):
        return str(o)
    if hasattr(o, "isoformat"):
        return o.isoformat()
    raise TypeError(type(o))


def _pdf_summary(pdf: ParsedPdf) -> dict[str, Any]:
    ocr = [p for p in pdf.pages if p.source == "ocr"]
    confs = [p.ocr_conf for p in ocr if p.ocr_conf is not None]
    return {"pages": len(pdf.pages), "ocr_pages": [p.pdf_page for p in ocr],
            "mean_ocr_conf": round(sum(confs) / len(confs), 1) if confs else None,
            "printed_offset": pdf.printed_offset,
            "inferred_labels": [p.pdf_page for p in pdf.pages if p.label_inferred]}


def parse_case(run_dir: Path) -> dict[str, Any]:
    docs = load_manifest(run_dir)
    candidates: list[ExtractedFieldRecord] = []
    report: dict[str, Any] = {"documents": {}, "issues": []}
    parsed: dict[str, ParsedPdf] = {}

    for doc in docs:
        path = document_path(doc)
        if doc.doc_type == DocType.CME_SUMMARY:
            recs = parse_cme(doc, path)
            candidates += recs
            report["documents"][doc.doc_id] = {"file": doc.file_name, "fields": len(recs)}
            continue
        if path.suffix.lower() != ".pdf" or doc.doc_type in (DocType.TEMPLATE, DocType.GOVERNANCE):
            continue
        lang = "eng+hin" if doc.doc_type == DocType.PRICE_BAND_AD and "jansatta" in doc.file_name.lower() else "eng"
        pdf = parse_pdf(path, doc.checksum_sha256, lang=lang)
        parsed[doc.doc_id] = pdf
        entry = {"file": doc.file_name} | _pdf_summary(pdf)
        recs: list[ExtractedFieldRecord] = []
        if doc.doc_type == DocType.ANCHOR_FILING:
            recs, checks = parse_anchor(doc, pdf)
            entry["checks"] = checks
        elif doc.doc_type == DocType.EXCHANGE_FILING:
            recs = parse_post_anchor(doc, pdf) if "postanchor" in doc.file_name.lower() else \
                parse_nse_issue_info(doc, pdf)
        elif doc.doc_type == DocType.PRICE_BAND_AD:
            recs = parse_price_band_ad(doc, pdf)
        elif doc.doc_type == DocType.RATING_RATIONALE:
            recs = parse_rating(doc, pdf)
        elif doc.doc_type == DocType.RHP:
            sections = build_section_map(pdf)
            (run_dir / "sections.json").write_text(json.dumps(
                {k: {"title": s.title, "start_pdf": s.start_pdf, "end_pdf": s.end_pdf,
                     "start_printed": pdf.label(s.start_pdf), "verified": s.verified} for k, s in sections.items()},
                indent=2), encoding="utf-8")
            from ..extract.rhp_tables import extract_rhp_tables
            from ..extract.rhp_text import extract_rhp_text

            t_recs, t_issues = extract_rhp_tables(doc, pdf, sections)
            x_recs, x_issues = extract_rhp_text(doc, pdf, sections)
            from ..extract.rhp_narrative import extract_rhp_narrative

            n_recs, n_issues = extract_rhp_narrative(doc, pdf, sections)
            recs = t_recs + x_recs + n_recs
            entry["extraction_issues"] = t_issues + x_issues + n_issues
            missing = missing_required(sections)
            entry["sections"] = len(sections)
            entry["sections_unverified"] = [k for k, s in sections.items() if not s.verified]
            if missing:
                report["issues"].append({"doc": doc.doc_id, "issue": "RHP sections not found", "keys": missing})
        elif doc.doc_type == DocType.INVESTMENT_POLICY:
            clauses = {}
            for cid, c in load_policy()["clauses"].items():
                text, pno = policy_clause_text(pdf, c["printed_page"], locate=c.get("locate"), row=c.get("row"))
                clauses[cid] = {"text": text, "pdf_page": pno, "printed_page": c["printed_page"],
                                "source_file": doc.file_name, "doc_id": doc.doc_id}
            (run_dir / "policy_clauses.json").write_text(json.dumps(clauses, indent=2, ensure_ascii=False),
                                                         encoding="utf-8")
            entry["clauses_found"] = sum(1 for c in clauses.values() if c["text"])
            entry["clauses_total"] = len(clauses)
        entry["fields"] = len(recs)
        candidates += recs
        report["documents"][doc.doc_id] = entry

    for i, r in enumerate(candidates, start=1):
        r.record_id = f"C{i:04d}"
    with (run_dir / "candidates.jsonl").open("w", encoding="utf-8") as fh:
        for r in candidates:
            fh.write(json.dumps(r.model_dump(mode="json"), ensure_ascii=False) + "\n")
    (run_dir / "parse_report.json").write_text(json.dumps(report, indent=2, default=_json_default),
                                               encoding="utf-8")
    report["candidates"] = len(candidates)
    report["_parsed"] = parsed
    return report


def load_candidates(run_dir: Path) -> list[ExtractedFieldRecord]:
    with (run_dir / "candidates.jsonl").open(encoding="utf-8") as fh:
        return [ExtractedFieldRecord.model_validate_json(line) for line in fh if line.strip()]
