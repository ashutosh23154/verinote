"""RHP section map, built from the document's own table of contents (not by AI).

Each TOC entry gives a title and a printed page. The printed page is converted to a PDF page with the detected
offset, then verified by finding the title near the top of that page (searching a few pages either side if the
TOC is off). Sections run until the next entry starts. Extractors read only their own sections.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cache

import yaml

from ..paths import CONFIG_DIR
from .pdf import ParsedPdf, normalise_ws

_TOC_LINE = re.compile(r"^(?P<title>.*?)\s*\.{3,}\s*(?P<page>\d{1,4})\s*$")
_SECTION_PREFIX = re.compile(r"^SECTION\s+[IVXLC]+\s*[-–:]\s*", re.IGNORECASE)
SEARCH_WINDOW = 4


@dataclass
class Section:
    key: str | None
    title: str
    toc_printed_page: int
    start_pdf: int
    end_pdf: int
    verified: bool  # title found on the start page

    def pages(self) -> range:
        return range(self.start_pdf, self.end_pdf + 1)


@cache
def _config() -> tuple[list[tuple[str, re.Pattern[str]]], list[str]]:
    cfg = yaml.safe_load((CONFIG_DIR / "rhp_sections.yaml").read_text(encoding="utf-8"))
    pats = [(k, re.compile(v, re.IGNORECASE)) for k, v in cfg["sections"].items()]
    return pats, cfg["required"]


def find_toc_pages(pdf: ParsedPdf, max_pages: int = 15) -> list[int]:
    start = next((p.pdf_page for p in pdf.pages[:max_pages] if "TABLE OF CONTENTS" in p.text.upper()), None)
    if start is None:
        return []
    pages = [start]
    # The TOC may continue onto following pages while they keep producing dotted entries.
    for p in pdf.pages[start: start + 3]:
        if sum(1 for ln in p.text.splitlines() if _TOC_LINE.match(ln.strip())) >= 3:
            pages.append(p.pdf_page)
        else:
            break
    return pages


def parse_toc(pdf: ParsedPdf) -> list[tuple[str, int]]:
    entries: list[tuple[str, int]] = []
    pending = ""
    for pno in find_toc_pages(pdf):
        for raw in pdf.page(pno).text.splitlines():
            line = raw.strip()
            if not line or line.upper() == "TABLE OF CONTENTS":
                continue
            m = _TOC_LINE.match(line)
            if m:
                title = normalise_ws(f"{pending} {m.group('title')}")
                entries.append((title, int(m.group("page"))))
                pending = ""
            elif line.isupper() and len(line) > 3 and not line.isdigit():
                pending = normalise_ws(f"{pending} {line}")  # title wrapped onto the next line
            else:
                pending = ""
    return entries


def _key_for(title: str) -> str | None:
    clean = _SECTION_PREFIX.sub("", title).strip()
    for key, pat in _config()[0]:
        if pat.search(clean):
            return key
    return None


def _title_on_page(pdf: ParsedPdf, pdf_page: int, title: str) -> bool:
    if not 1 <= pdf_page <= len(pdf.pages):
        return False
    head = normalise_ws(pdf.page(pdf_page).text[:1500]).upper()
    clean = normalise_ws(_SECTION_PREFIX.sub("", title)).upper()
    return clean[:60] in head


def build_section_map(pdf: ParsedPdf) -> dict[str, Section]:
    entries = parse_toc(pdf)
    offset = pdf.printed_offset or 0
    located: list[tuple[str, int, int, bool]] = []
    for title, printed in entries:
        guess = printed + offset
        found = guess if _title_on_page(pdf, guess, title) else None
        if found is None:
            for d in range(1, SEARCH_WINDOW + 1):
                for cand in (guess + d, guess - d):
                    if _title_on_page(pdf, cand, title):
                        found = cand
                        break
                if found:
                    break
        located.append((title, printed, found or guess, found is not None))

    starts = sorted({start for _, _, start, _ in located})
    last = len(pdf.pages)
    sections: dict[str, Section] = {}
    for title, printed, start, verified in located:
        later = [s for s in starts if s > start]
        end = (later[0] - 1) if later else last
        key = _key_for(title)
        sec = Section(key, title, printed, start, end, verified)
        name = key or f"_untyped:{title}"
        # A "SECTION V – FINANCIAL INFORMATION" header and its first chapter can share a start page; keep the
        # first mapping for a key.
        sections.setdefault(name, sec)
    toc = find_toc_pages(pdf)
    if toc:
        first = min((s.start_pdf for s in sections.values()), default=toc[-1] + 1)
        sections["cover"] = Section("cover", "Cover pages", 0, 1, max(1, first - 1), True)
    return sections


def missing_required(sections: dict[str, Section]) -> list[str]:
    return [k for k in _config()[1] if k not in sections]
