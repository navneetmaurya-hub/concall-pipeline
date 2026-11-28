"""Remove the usual PDF mess: repeated headers/footers, page numbers, hyphenation."""
from __future__ import annotations

import re
from collections import Counter

PAGE_NUM = re.compile(
    r"^\s*(?:[-–—]\s*)?(?:page\s*)?\d{1,3}(?:\s*(?:of|/)\s*\d{1,3})?(?:\s*[-–—])?\s*$", re.I)


def _norm(line: str) -> str:
    return re.sub(r"\d+", "#", line.strip().lower())


def remove_repeated_lines(pages: list[str]) -> list[str]:
    """Drop lines that recur in the top/bottom of many pages (running headers/footers)."""
    n = len(pages)
    if n < 4:
        return pages
    counts: Counter[str] = Counter()
    for p in pages:
        lines = [l for l in p.splitlines() if l.strip()]
        if len(lines) <= 8:  # too short for header/footer logic to be safe
            continue
        edge = lines[:3] + lines[-3:]
        for key in {_norm(l) for l in edge if len(l.strip()) <= 140}:
            counts[key] += 1
    threshold = max(3, int(0.4 * n))
    repeated = {k for k, c in counts.items() if c >= threshold}
    cleaned = []
    for p in pages:
        lines = [l for l in p.splitlines() if l.strip()]
        if len(lines) <= 8:
            cleaned.append("\n".join(lines))
            continue
        head, tail = set(range(3)), set(range(len(lines) - 3, len(lines)))
        keep = [l for i, l in enumerate(lines)
                if not ((i in head or i in tail) and _norm(l) in repeated)]
        cleaned.append("\n".join(keep))
    return cleaned


def strip_page_numbers(text: str) -> str:
    return "\n".join(l for l in text.splitlines() if not PAGE_NUM.match(l))


def clean_pages(pages: list[str]) -> str:
    pages = remove_repeated_lines(pages)
    text = "\n".join(strip_page_numbers(p) for p in pages)
    text = text.replace("\u00ad", "")  # soft hyphen
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)  # de-hyphenate line wraps
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()
