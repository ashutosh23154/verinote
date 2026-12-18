#!/usr/bin/env python3
"""Build the local denylist used by check_public_safety.py.

Reads the confidential inputs at runtime and writes the terms that must never
appear in the public repo to ``data/local/sensitive_terms.txt`` (gitignored):

* every number in the Capital Market Exposure deck;
* the bank's limits, exposure and portfolio figures and portfolio names from the
  sample IPO Working and IC Note (tables about limits / exposure / portfolio);
* all text of the sample workbook's non-IPO sheets (one holds personal data);
* phrases built from every bank-internal policy threshold in data/local/internal_policy.yaml
  (e.g. "<x>% of net worth", "at least <n> years"), so internal limits cannot be committed.

Numbers that also appear in the public inputs (RHP, NSE, anchor letter, ads) are
skipped, so public IPO facts never trip the check. Nothing sensitive is
hard-coded in this script: cell ranges and table keywords only.
"""

from __future__ import annotations

import re
import sys
import zipfile
from decimal import Decimal, InvalidOperation
from pathlib import Path
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from verinote.paths import LOCAL_DIR, package_folder

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
NUM_RX = re.compile(r"\d[\d,]*(?:\.\d+)?")
SHEET_INTERNAL_RANGES = {
    # sheet name (stripped) -> list of (min_row, max_row) blocks holding bank-internal figures
    "IPO Summary": [(71, 91)],
}
IPO_SHEETS = {"IPO working", "IPO Summary"}
TABLE_KEYWORDS = re.compile(r"\b(limits?|exposure|portfolio)\b", re.IGNORECASE)


def significant(num: str) -> bool:
    digits = re.sub(r"[^\d]", "", num).lstrip("0")
    return len(digits) >= 3


def canon(num: str) -> list[str]:
    """Return textual variants of a number: as written, without commas, 2-dp and integer forms."""
    plain = num.replace(",", "")
    out = {plain}
    try:
        d = Decimal(plain)
        out.add(f"{d:.2f}")
        if d == d.to_integral_value():
            out.add(str(int(d)))
    except InvalidOperation:
        pass
    return sorted(out)


def public_corpus() -> str:
    import pymupdf as fitz

    parts = []
    for pdf in package_folder("public_inputs").glob("*.pdf"):
        with fitz.open(pdf) as doc:
            parts.extend(page.get_text() for page in doc)
    text = "\n".join(parts)
    return re.sub(r"(?<=\d),(?=\d)", "", text)


def is_public(num: str, corpus: str) -> bool:
    return any(re.search(rf"(?<![\d.]){re.escape(v)}(?!\d)", corpus) for v in canon(num))


def from_cme(terms: set[str], corpus: str) -> None:
    from pptx import Presentation

    for pptx in package_folder("internal_inputs").glob("*.pptx"):
        prs = Presentation(str(pptx))
        for slide in prs.slides:
            for shape in slide.shapes:
                texts = []
                if shape.has_text_frame:
                    texts.append(shape.text_frame.text)
                if shape.has_table:
                    texts.extend(c.text for row in shape.table.rows for c in row.cells)
                for t in texts:
                    for n in NUM_RX.findall(t):
                        if significant(n) and not is_public(n, corpus):
                            terms.update(canon(n))


def from_sample_xlsx(terms: set[str], corpus: str) -> None:
    import openpyxl

    for xlsx in package_folder("expected_output").glob("*.xlsx"):
        wb = openpyxl.load_workbook(xlsx, data_only=True)
        for ws in wb:
            name = ws.title.strip()
            if name not in IPO_SHEETS:
                # Unrelated / personal-data sheets: denylist every text line.
                for row in ws.iter_rows(values_only=True):
                    for v in row:
                        if isinstance(v, str) and len(v.strip()) >= 12:
                            terms.add(v.strip())
                continue
            for lo, hi in SHEET_INTERNAL_RANGES.get(name, []):
                for row in ws.iter_rows(min_row=lo, max_row=hi, values_only=True):
                    for v in row:
                        if isinstance(v, (int, float)) and not isinstance(v, bool):
                            n = f"{Decimal(str(v)).quantize(Decimal('0.01'))}"
                            if significant(n) and not is_public(n, corpus):
                                terms.update(canon(n))
                        elif isinstance(v, str):
                            for n in NUM_RX.findall(v):
                                if significant(n) and not is_public(n, corpus):
                                    terms.update(canon(n))


def from_sample_docx(terms: set[str], corpus: str) -> None:
    for docx in package_folder("expected_output").glob("*.docx"):
        root = ET.fromstring(zipfile.ZipFile(docx).read("word/document.xml"))
        for tbl in root.iter(W + "tbl"):
            rows = [
                ["".join(t.text or "" for t in tc.iter(W + "t")) for tc in tr.findall(W + "tc")]
                for tr in tbl.iter(W + "tr")
            ]
            # Decide by the header row only: body text such as "Limited" must not qualify a table.
            header = " ".join(rows[0]) if rows else ""
            if not TABLE_KEYWORDS.search(header):
                continue
            is_portfolio = re.search(r"\bportfolio\b", header, re.IGNORECASE) is not None
            for r in rows:
                for cell in r:
                    for n in NUM_RX.findall(cell):
                        if significant(n) and not is_public(n, corpus):
                            terms.update(canon(n))
                if is_portfolio and r and r[0].strip():
                    label = r[0].strip()
                    # Portfolio holdings are internal; skip generic row labels.
                    if label.lower() not in {"existing equity", "main board ipo", "sme ipo", "total",
                                             "portfolio exposure *", "portfolio exposure"}:
                        terms.add(label)


def internal_policy_phrases() -> set[str]:
    """Phrases that would state an internal policy threshold. Values are read from the local file only."""
    import yaml

    path = LOCAL_DIR / "internal_policy.yaml"
    if not path.exists():
        return set()
    params = (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("params") or {}
    flat: dict[str, object] = {}

    def walk(prefix: str, node: object) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                walk(f"{prefix}{k}.", v)
        else:
            flat[prefix.rstrip(".")] = node

    walk("", params)
    public_years = {3}  # "3 years" profitability is in the public brief
    out: set[str] = set()
    for key, v in flat.items():
        if v is None or isinstance(v, bool):
            continue
        if isinstance(v, str):
            label = v.strip().lower()
            out.update({label, label.replace("-", " "), label.replace(" ", "-")})
            first = label.split()[0]
            if len(first) >= 4:
                out.update({first, first.replace("-", " ")})
            continue
        n = f"{v:g}" if isinstance(v, float) else str(v)
        if key.endswith("pct_of_net_worth"):
            for tpl in ("{n}% of net worth", "{n}% of the bank's net worth", "{n}% of bank's net worth",
                        "{n}% of networth", "{n} percent of net worth", "{n} per cent of net worth"):
                out.add(tpl.format(n=n))
            if "." in n:
                out.add(f"{n}%")  # distinctive decimal percentages, e.g. a 1.x% limit
        elif key.endswith("free_float_min_pct"):
            out.update({f"{n}% free float", f"free float of at least {n}%", f"free float at least {n}%",
                        f"free float ≥ {n}%", f"free float >= {n}%"})
        elif key.endswith("holding_max_pct"):
            out.update({f"holding below {n}%", f"holding < {n}%", f"holding less than {n}%",
                        f"less than {n}% in any company"})
        elif key.endswith("years") and int(float(n)) not in public_years:
            out.update({f"at least {n} years", f"{n}-year track record", f"{n} year track record",
                        f"track record of {n} years", f"{n} years prior to listing", f"{n} years before listing",
                        f"profitable {n} years", f"profitability of at least {n} years", f"last {n} years"})
    return out


def main() -> int:
    corpus = public_corpus()
    terms: set[str] = set()
    from_cme(terms, corpus)
    from_sample_xlsx(terms, corpus)
    from_sample_docx(terms, corpus)
    terms |= internal_policy_phrases()
    LOCAL_DIR.mkdir(parents=True, exist_ok=True)
    out = LOCAL_DIR / "sensitive_terms.txt"
    header = "# Local denylist for check_public_safety.py. Generated; never commit.\n"
    out.write_text(header + "\n".join(sorted(terms)) + "\n", encoding="utf-8")
    print(f"Wrote {len(terms)} terms to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
