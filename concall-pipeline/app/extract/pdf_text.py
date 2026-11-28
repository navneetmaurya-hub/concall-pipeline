"""PDF -> per-page text, with a simple two-column layout heuristic."""
from __future__ import annotations

from pathlib import Path

import pymupdf as fitz  # PyMuPDF


def _ordered_blocks(page: "fitz.Page") -> list[tuple]:
    blocks = [b for b in page.get_text("blocks") if b[6] == 0 and b[4].strip()]
    if not blocks:
        return []
    mid = page.rect.width / 2
    left = [b for b in blocks if b[2] <= mid * 1.05]
    right = [b for b in blocks if b[0] >= mid * 0.95]
    spanning = [b for b in blocks if b not in left and b not in right]
    two_col = len(left) >= 3 and len(right) >= 3 and len(spanning) <= 0.2 * len(blocks)
    if not two_col:
        return sorted(blocks, key=lambda b: (round(b[1]), b[0]))
    col_top = min(b[1] for b in left + right)
    head = sorted([b for b in spanning if b[1] < col_top + 5], key=lambda b: b[1])
    tail = sorted([b for b in spanning if b[1] >= col_top + 5], key=lambda b: b[1])
    return head + sorted(left, key=lambda b: b[1]) + sorted(right, key=lambda b: b[1]) + tail


def extract_pages(path: Path) -> list[str]:
    """Return one text string per page (empty string for pages with no text layer)."""
    pages: list[str] = []
    with fitz.open(path) as doc:
        for page in doc:
            pages.append("\n".join(b[4].strip() for b in _ordered_blocks(page)))
    return pages


def avg_chars_per_page(pages: list[str]) -> float:
    return sum(len(p.strip()) for p in pages) / max(1, len(pages))
