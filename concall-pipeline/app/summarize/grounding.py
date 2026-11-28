"""Anti-hallucination checks. Every claim must be traceable to the transcript."""
from __future__ import annotations

import re

from rapidfuzz import fuzz

NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s%.,/&-]", " ", text.lower())).strip()


def numbers_in(text: str) -> set[str]:
    """All numbers in a text, normalised ('4,500' -> '4500')."""
    out = set()
    for m in NUM.findall(text):
        n = m.replace(",", "").rstrip(".")
        out.add(n)
        if "." in n:
            out.add(n.rstrip("0").rstrip("."))
    return out


def quote_supported(quote: str, source_norm: str, threshold: int = 88) -> bool:
    """Is this quote (nearly) verbatim present in the source? Exact first, fuzzy as fallback."""
    q = norm(quote)
    if len(q) < 12:
        return False
    if q in source_norm:
        return True
    return fuzz.partial_ratio(q, source_norm) >= threshold


def numbers_supported(text: str, source_numbers: set[str]) -> bool:
    """Every number we state must appear in the transcript."""
    nums = numbers_in(text)
    return all(n in source_numbers for n in nums)


def unsupported_numbers(text: str, source_numbers: set[str]) -> list[str]:
    return sorted(n for n in numbers_in(text) if n not in source_numbers)
