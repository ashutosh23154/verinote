#!/usr/bin/env python3
"""Generate the local answer-key workbook for human verification.

Writes data/local/answer_key/tonbo_answer_key.xlsx (gitignored). One row per field and period from the field
catalogue, plus one row per calculated metric. Where the sample IPO Working / IC Note holds the value, it is
pre-filled in `sample_value` so verifiers can check it against the source documents. The sample is a format
and logic reference only: a value enters the answer key only after a person finds it in the RHP (or another
primary source) and records the page.

Run:  .venv/bin/python scripts/make_answer_key_template.py [--force]
"""

from __future__ import annotations

import argparse
import re
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

from verinote.catalogue import load_fields, load_metrics
from verinote.paths import LOCAL_DIR, package_folder

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
OUT = LOCAL_DIR / "answer_key" / "tonbo_answer_key.xlsx"
VERDICTS = ["AGREES", "CORRECTED", "NOT_IN_SOURCE", "NOT_APPLICABLE", "MISSING_IN_SOURCES"]

# Where the sample workbook holds calculated values (cell references only; values are read at run time).
METRIC_SAMPLE_REFS: list[tuple[str, str, str]] = [
    # (metric id, price basis / scenario, sheet!cell)
    ("issue_size", "upper_band", "IPO Summary!B5"),
    ("issue_size", "lower_band", "IPO Summary!F5"),
    ("market_cap_post", "upper_band", "IPO Summary!B41"),
    ("eps_computed", "FY2026", "IPO Summary!B20"),
    ("pe", "upper_band", "IPO Summary!B21"),
    ("pe", "lower_band", "IPO Summary!B22"),
    ("pb", "upper_band", "IPO Summary!G26"),
    ("free_float_primary", "offer", "IPO Summary!C56"),
    ("holding_cap_shares", "1pct_of_post_issue", "IPO Summary!D40"),
    ("stop_loss_price", "loss_per_share_at_upper_band", "IPO Summary!D22"),
    ("money_blocked_days", "offer", "IPO Summary!B14"),
    ("gmp_premium_pct", "upper_band", "IPO Summary!C25"),
    ("anchor_amount", "anchor_price", "IPO Summary!D31"),
    ("application_shares", "proposed", "IPO Summary!C46"),
    ("expected_allotment_value", "oversubscription_25x", "IPO Summary!B47"),
    ("expected_allotment_value", "oversubscription_50x", "IPO Summary!B48"),
    ("expected_allotment_value", "oversubscription_75x", "IPO Summary!B49"),
    ("expected_allotment_value", "oversubscription_100x", "IPO Summary!B50"),
    ("post_issue_holding_pct", "oversubscription_25x", "IPO Summary!D47"),
    ("post_issue_holding_pct", "oversubscription_50x", "IPO Summary!D48"),
    ("limit_regulatory_aggregate_equity", "internal", "IPO Summary!C72"),
    ("limit_internal_single_ipo", "internal", "IPO Summary!C74"),
    ("limit_internal_total_ipo", "internal", "IPO Summary!C75"),
    ("headroom_before", "internal_total_ipo", "IPO Summary!E75"),
    ("headroom_after_application", "internal_total_ipo", "IPO Summary!I75"),
]
METRIC_DOCX_ROWS = [("ebitda_margin", "EBIDTA Margin"), ("pat_margin", "PAT Margin")]


def read_xlsx_cell(wb: openpyxl.Workbook, ref: str):
    sheet, cell = ref.split("!")
    for ws in wb.worksheets:
        if ws.title.strip() == sheet.strip():
            return ws[cell].value
    return None


def docx_tables(path: Path) -> list[list[list[str]]]:
    root = ET.fromstring(zipfile.ZipFile(path).read("word/document.xml"))
    tables = []
    for tbl in root.iter(W + "tbl"):
        rows = []
        for tr in tbl.iter(W + "tr"):
            rows.append(
                [" ".join("".join(t.text or "" for t in p.iter(W + "t")) for p in tc.iter(W + "p")).strip()
                 for tc in tr.findall(W + "tc")]
            )
        tables.append(rows)
    return tables


def financial_table(tables: list[list[list[str]]]) -> list[list[str]] | None:
    """The sample IC note's 'Key Financial Numbers' table: header 'Particulars' + period columns."""
    for rows in tables:
        if rows and rows[0] and rows[0][0].strip().lower() == "particulars" and any(
            re.search(r"20\d\d", c) for c in rows[0][1:]
        ):
            return rows
    return None


def period_label(header: str) -> str:
    h = header.strip()
    m = re.match(r"(?i)(june|september|december)\s+\d+,\s*(20\d\d)", h)
    if m:
        return f"STUB_{m.group(1)[:3].upper()}{m.group(2)}"
    m = re.search(r"(20\d\d)", h)
    return f"FY{m.group(1)}" if m else h


def docx_row_values(table: list[list[str]], row_label: str) -> dict[str, str]:
    header = table[0]
    for row in table[1:]:
        if row and row[0].strip().lower().startswith(row_label.strip().lower()):
            return {period_label(header[i]): row[i] for i in range(1, min(len(header), len(row)))}
    return {}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="overwrite an existing workbook")
    args = ap.parse_args()
    if OUT.exists() and not args.force:
        print(f"{OUT} exists; not overwriting (use --force). Verifiers may have filled it in.")
        return 1

    exp = package_folder("expected_output")
    sample_xlsx = next(exp.glob("*.xlsx"))
    sample_docx = next(exp.glob("*.docx"))
    wb_sample = openpyxl.load_workbook(sample_xlsx, data_only=True)
    fin = financial_table(docx_tables(sample_docx)) or [["Particulars"]]
    periods = [period_label(h) for h in fin[0][1:]] or ["FY_LATEST"]

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "fields"
    cols = ["field_name", "period", "group", "criticality", "expected_unit", "sample_value", "sample_ref",
            "verified_value", "verified_unit", "source_file", "printed_page", "pdf_page", "verbatim_quote",
            "verdict", "verified_by", "note"]
    ws.append(cols)
    for spec in load_fields().fields:
        ref = spec.sample_ref or {}
        if spec.periods == "restated":
            row_vals = docx_row_values(fin, ref["docx_table"]["row"]) if "docx_table" in ref else {}
            for per in periods:
                ws.append([spec.field_name, per, spec.group, spec.criticality.value, spec.unit or "",
                           row_vals.get(per, ""), f"IC note table: {ref['docx_table']['row']}" if row_vals else "",
                           "", "", "", "", "", "", "", "", ""])
        else:
            val = read_xlsx_cell(wb_sample, ref["xlsx"]) if "xlsx" in ref else ""
            ws.append([spec.field_name, spec.periods.upper(), spec.group, spec.criticality.value, spec.unit or "",
                       "" if val is None else str(val), ref.get("xlsx", ""), "", "", "", "", "", "", "", "", ""])

    wm = wb.create_sheet("metrics")
    mcols = ["metric", "basis_or_scenario", "formula", "sample_value", "sample_ref", "hand_value",
             "inputs_used", "verdict", "verified_by", "note"]
    wm.append(mcols)
    formulas = {m["id"]: m["formula"] for m in load_metrics()}
    for mid, basis, ref in METRIC_SAMPLE_REFS:
        val = read_xlsx_cell(wb_sample, ref)
        wm.append([mid, basis, formulas.get(mid, ""), "" if val is None else str(val), ref, "", "", "", "", ""])
    for mid, label in METRIC_DOCX_ROWS:
        for per, val in docx_row_values(fin, label).items():
            wm.append([mid, per, formulas.get(mid, ""), val, f"IC note table: {label}", "", "", "", "", ""])

    wi = wb.create_sheet("instructions", 0)
    for line in [
        "VeriNote answer key: Tonbo Imaging India Ltd. CONFIDENTIAL: stays in data/local/, never committed.",
        "",
        "Goal: for every row, find the value in a PRIMARY source and record where. The sample output is NOT evidence.",
        "1. Open the source (RHP first; then NSE pages, price-band ad, anchor letter, rating rationale, policy, CME).",
        "2. Enter verified_value exactly as printed, verified_unit from the table caption (e.g. 'in ₹ million').",
        "3. printed_page = number printed on the page (RHP printed = PDF page - 5); pdf_page = viewer page.",
        "4. verbatim_quote = the shortest exact text that shows the value (for the rating rationale: the fact only).",
        "5. verdict: AGREES (sample = source after unit conversion), CORRECTED (sample differs: explain in note),",
        "   NOT_IN_SOURCE (sample value cannot be found in any source), NOT_APPLICABLE, MISSING_IN_SOURCES.",
        "6. metrics sheet: compute hand_value yourself from verified inputs (calculator or a fresh sheet, unrounded),",
        "   list inputs_used, and compare with sample_value.",
        "7. Fill verified_by with your initials. Split rows between the two verifiers by group to avoid overlap.",
        "",
        "Known traps: RHP tables are in ₹ million, the sample uses ₹ crore (÷ 10). The RHP leaves the price as ₹[●];",
        "price band and lot come from NSE pages / price-band ad. Internal figures (net worth, exposure, portfolio)",
        "exist only in the sample: mark them NOT_IN_SOURCE unless found in the CME deck or policy extract.",
    ]:
        wi.append([line])
    wi.column_dimensions["A"].width = 120

    header_fill = PatternFill("solid", fgColor="1F3864")
    for sheet, widths in ((ws, [30, 14, 14, 13, 12, 18, 18, 18, 14, 22, 11, 9, 50, 16, 11, 40]),
                          (wm, [30, 28, 60, 18, 18, 18, 40, 16, 11, 40])):
        for i, w in enumerate(widths, start=1):
            sheet.column_dimensions[openpyxl.utils.get_column_letter(i)].width = w
        for c in sheet[1]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = header_fill
            c.alignment = Alignment(wrap_text=True)
        sheet.freeze_panes = "B2"
        verdict_col = openpyxl.utils.get_column_letter(sheet[1][[c.value for c in sheet[1]].index("verdict")].column)
        dv = DataValidation(type="list", formula1='"' + ",".join(VERDICTS) + '"', allow_blank=True)
        sheet.add_data_validation(dv)
        dv.add(f"{verdict_col}2:{verdict_col}{sheet.max_row}")

    OUT.parent.mkdir(parents=True, exist_ok=True)
    wb.save(OUT)
    print(f"Wrote {OUT}: {ws.max_row - 1} field rows, {wm.max_row - 1} metric rows")
    return 0


if __name__ == "__main__":
    sys.exit(main())
