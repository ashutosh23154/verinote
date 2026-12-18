"""PDF text with page provenance: text layer where usable, Tesseract OCR where not.

Every page keeps its PDF page number, its printed page label (what bankers cite), where its text came from
(text layer or OCR, with mean OCR confidence) and, for OCR pages, word boxes in PDF points. OCR output is cached
under runs/cache/ocr/<sha256>/ so repeated runs are fast and deterministic.
"""

from __future__ import annotations

import json
import re
import statistics
import unicodedata
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path

import pymupdf

from ..paths import RUNS_DIR

OCR_DPI = 300
OCR_CACHE = RUNS_DIR / "cache" / "ocr"


@dataclass
class Word:
    x0: float
    y0: float
    x1: float
    y1: float
    text: str
    conf: float | None = None  # OCR confidence 0-100; None for text-layer words


@dataclass
class Page:
    pdf_page: int  # 1-based
    text: str
    source: str  # "text_layer" | "ocr"
    ocr_conf: float | None = None
    printed_label: str | None = None
    label_inferred: bool = False
    words: list[Word] = field(default_factory=list)  # filled for OCR pages; text-layer words read on demand


@dataclass
class ParsedPdf:
    path: Path
    checksum: str
    pages: list[Page]
    printed_offset: int | None  # printed = pdf - offset, when one offset fits most pages

    def page(self, pdf_page: int) -> Page:
        return self.pages[pdf_page - 1]

    def label(self, pdf_page: int) -> str:
        return self.pages[pdf_page - 1].printed_label or str(pdf_page)

    def pdf_page_for_label(self, label: str | int) -> int | None:
        for p in self.pages:
            if p.printed_label == str(label):
                return p.pdf_page
        return None

    def find(self, needle: str, pages: range | None = None) -> list[int]:
        """PDF pages whose text contains needle (whitespace- and case-insensitive)."""
        n = normalise_ws(needle).lower()
        rng = pages or range(1, len(self.pages) + 1)
        return [p for p in rng if n in normalise_ws(self.pages[p - 1].text).lower()]


# ---------------------------------------------------------------- text helpers


def normalise_ws(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def text_quality(text: str) -> float:
    """Share of characters that are ordinary letters, digits, punctuation or whitespace.

    Pages whose text layer uses an unmapped font encoding (e.g. the price-band ads) score near zero.
    """
    if not text:
        return 0.0
    good = 0
    for ch in text:
        cat = unicodedata.category(ch)
        if ch.isspace() or cat[0] in {"L", "N", "P", "S", "Z"}:
            good += 1
    return good / len(text)


def needs_ocr(page: pymupdf.Page, text: str) -> bool:
    stripped = text.strip()
    if text_quality(text) < 0.9:
        return True
    return len(stripped) < 40 and bool(page.get_images())


# ---------------------------------------------------------------- OCR


def _ocr_page(page: pymupdf.Page, lang: str) -> tuple[str, list[Word], float | None]:
    import pytesseract
    from PIL import Image

    pix = page.get_pixmap(dpi=OCR_DPI, colorspace=pymupdf.csGRAY)
    img = Image.frombytes("L", (pix.width, pix.height), pix.samples)
    data = pytesseract.image_to_data(img, lang=lang, config="--psm 3", output_type=pytesseract.Output.DICT)
    scale = 72.0 / OCR_DPI
    words: list[Word] = []
    lines: dict[tuple[int, int, int], list[str]] = {}
    for i, txt in enumerate(data["text"]):
        txt = (txt or "").strip()
        conf = float(data["conf"][i])
        if not txt or conf < 0:
            continue
        x, y, w, h = data["left"][i], data["top"][i], data["width"][i], data["height"][i]
        words.append(Word(x * scale, y * scale, (x + w) * scale, (y + h) * scale, txt, conf))
        key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
        lines.setdefault(key, []).append(txt)
    text = "\n".join(" ".join(v) for v in lines.values())
    mean = statistics.fmean(w.conf for w in words if w.conf is not None) if words else None
    return text, words, mean


def _cached_ocr(checksum: str, page: pymupdf.Page, lang: str) -> tuple[str, list[Word], float | None]:
    path = OCR_CACHE / checksum / f"{lang.replace('+', '_')}_p{page.number + 1:04d}.json"
    if path.exists():
        d = json.loads(path.read_text(encoding="utf-8"))
        return d["text"], [Word(**w) for w in d["words"]], d["conf"]
    text, words, conf = _ocr_page(page, lang)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"text": text, "words": [asdict(w) for w in words], "conf": conf},
                               ensure_ascii=False), encoding="utf-8")
    return text, words, conf


# ---------------------------------------------------------------- printed page labels

# "25 | Page" footers, tolerant of OCR noise: "25] Page", "26/P age", "41|[Page", "43 [Peae".
_FOOTER_PAGE = re.compile(r"(?m)^\s*(\d{1,4})\s*[\]|/\[(!lI]+\s*\[?\s*P\s*[ae]\s*[ag]")
_BARE_NUMBER = re.compile(r"^\d{1,4}$")


def _candidates(text: str) -> list[int]:
    out = [int(m.group(1)) for m in _FOOTER_PAGE.finditer(text)]
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    for ln in lines[:3] + lines[-3:]:
        if _BARE_NUMBER.match(ln):
            out.append(int(ln))
    return out


def assign_printed_labels(pages: list[Page]) -> int | None:
    """Detect printed page numbers. Uses one document-wide offset when it explains most pages
    (e.g. RHP: printed = pdf - 5); otherwise per-page labels (e.g. a policy extract with gaps)."""
    offsets = Counter()
    per_page: dict[int, int] = {}
    for p in pages:
        cands = _candidates(p.text)
        footer = [int(m.group(1)) for m in _FOOTER_PAGE.finditer(p.text)]
        if footer:
            per_page[p.pdf_page] = footer[0]
        elif cands:
            per_page[p.pdf_page] = cands[0]
        for c in set(cands):
            offsets[p.pdf_page - c] += 1
    with_cands = sum(1 for p in pages if _candidates(p.text))
    if offsets and with_cands:
        off, support = offsets.most_common(1)[0]
        if support >= 0.6 * with_cands and support >= 3:
            for p in pages:
                n = p.pdf_page - off
                p.printed_label = str(n) if n >= 1 else None
            return off
    for p in pages:
        if p.pdf_page in per_page:
            p.printed_label = str(per_page[p.pdf_page])
    # Fill a single missing label when both neighbours are known and exactly two apart (marked as inferred).
    for i in range(1, len(pages) - 1):
        prev, cur, nxt = pages[i - 1], pages[i], pages[i + 1]
        if cur.printed_label is None and prev.printed_label and nxt.printed_label:
            a, b = int(prev.printed_label), int(nxt.printed_label)
            if b - a == 2:
                cur.printed_label = str(a + 1)
                cur.label_inferred = True
    return None


# ---------------------------------------------------------------- main entry


def parse_pdf(path: Path, checksum: str, *, ocr: str = "auto", lang: str = "eng") -> ParsedPdf:
    """ocr: 'auto' (OCR pages whose text layer is unusable), 'force' (OCR every page) or 'never'."""
    pages: list[Page] = []
    with pymupdf.open(path) as doc:
        for pg in doc:
            text = pg.get_text()
            use_ocr = ocr == "force" or (ocr == "auto" and needs_ocr(pg, text))
            if use_ocr:
                otext, words, conf = _cached_ocr(checksum, pg, lang)
                pages.append(Page(pg.number + 1, otext, "ocr", conf, words=words))
            else:
                pages.append(Page(pg.number + 1, text, "text_layer"))
    offset = assign_printed_labels(pages)
    return ParsedPdf(path, checksum, pages, offset)


def text_layer_words(path: Path, pdf_page: int) -> list[Word]:
    """Word boxes for a text-layer page (used for click-to-source highlighting)."""
    with pymupdf.open(path) as doc:
        return [Word(w[0], w[1], w[2], w[3], w[4]) for w in doc[pdf_page - 1].get_text("words")]


def locate(path: Path, pdf_page: int, quote: str) -> tuple[float, float, float, float] | None:
    """Bounding box of a quote on a text-layer page, or None if not found."""
    with pymupdf.open(path) as doc:
        hits = doc[pdf_page - 1].search_for(normalise_ws(quote))
    if not hits:
        return None
    r = hits[0]
    for h in hits[1:]:
        r |= h
    return (r.x0, r.y0, r.x1, r.y1)


def reread_line(path: Path, checksum: str, pdf_page: int, y0: float, y1: float,
                dpis: tuple[int, ...] = (400, 600), psms: tuple[int, ...] = (6, 7)) -> list[str]:
    """Re-OCR one full-width text line at higher resolutions; returns every read (cached).

    Used for numeric table lines where a single OCR pass is unreliable; callers must validate candidates
    (e.g. with an arithmetic identity printed in the same document), never vote blindly.
    """
    import pytesseract
    from PIL import Image

    key = OCR_CACHE / checksum / f"line_p{pdf_page:04d}_{int(y0)}_{int(y1)}.json"
    if key.exists():
        return json.loads(key.read_text(encoding="utf-8"))
    reads: list[str] = []
    with pymupdf.open(path) as doc:
        pg = doc[pdf_page - 1]
        clip = pymupdf.Rect(pg.rect.x0, y0 - 6, pg.rect.x1, y1 + 6)
        for dpi in dpis:
            pix = pg.get_pixmap(dpi=dpi, clip=clip, colorspace=pymupdf.csGRAY)
            img = Image.frombytes("L", (pix.width, pix.height), pix.samples)
            for psm in psms:
                reads.append(pytesseract.image_to_string(img, config=f"--psm {psm}").strip())
    key.parent.mkdir(parents=True, exist_ok=True)
    key.write_text(json.dumps(reads, ensure_ascii=False), encoding="utf-8")
    return reads
