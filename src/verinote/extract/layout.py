"""Rebuild table rows from word positions on a text-layer PDF page.

Words whose vertical centres lie within a small tolerance form one visual line. Each line splits into a label
(leading non-numeric words) and numeric cells (left to right), with each cell's bounding box kept for
click-to-source highlighting. This does not depend on the PDF's internal text order, which in RHP tables often
puts labels and numbers far apart.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

NUM_CELL = re.compile(r"^\(?[-−]?₹?\s?[\d,]*\d(\.\d+)?%?\)?%?\*?#?$|^-$|^–$|^NA$|^N\.A\.$|^Nil$|^\[●\]\*?$")
Y_TOL = 3.0


@dataclass
class Cell:
    text: str
    bbox: tuple[float, float, float, float]


@dataclass
class Row:
    pdf_page: int
    label: str
    cells: list[Cell] = field(default_factory=list)
    bbox: tuple[float, float, float, float] = (0, 0, 0, 0)

    @property
    def values(self) -> list[str]:
        return [c.text for c in self.cells]

    def text(self) -> str:
        return " ".join([self.label, *self.values]).strip()


def _is_num(tok: str) -> bool:
    return bool(NUM_CELL.match(tok.strip()))


def page_rows(doc: pymupdf.Document, pdf_page: int) -> list[Row]:
    words = doc[pdf_page - 1].get_text("words")  # x0, y0, x1, y1, text, block, line, word
    lines: list[list[tuple]] = []
    for w in sorted(words, key=lambda w: ((w[1] + w[3]) / 2, w[0])):
        yc = (w[1] + w[3]) / 2
        if lines and abs(((lines[-1][0][1] + lines[-1][0][3]) / 2) - yc) <= Y_TOL:
            lines[-1].append(w)
        else:
            lines.append([w])
    rows: list[Row] = []
    for ln in lines:
        ln.sort(key=lambda w: w[0])
        label_words, cells = [], []
        all_numeric = all(_is_num(w[4]) for w in ln)
        # Merge tokens split by spaces inside a number cell, e.g. "(3.20)" "*" → one cell.
        for w in ln:
            t = w[4]
            if _is_num(t) and (cells or label_words or all_numeric):
                if cells and t in {"*", "#"}:
                    continue
                cells.append(Cell(t, (w[0], w[1], w[2], w[3])))
            elif cells:
                # text after numbers (e.g. a trailing serial or note marker) ends the numeric part
                label_words.append(w)
            else:
                label_words.append(w)
        label = " ".join(w[4] for w in label_words if not cells or w[0] < cells[0].bbox[0])
        x0 = min(w[0] for w in ln)
        rows.append(Row(pdf_page, label.strip(), cells,
                        (x0, min(w[1] for w in ln), max(w[2] for w in ln), max(w[3] for w in ln))))
    return rows


def open_rows(path: Path, pages: range) -> list[Row]:
    with pymupdf.open(path) as doc:
        out: list[Row] = []
        for p in pages:
            out.extend(page_rows(doc, p))
        return out
