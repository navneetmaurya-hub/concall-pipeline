"""Faithfulness check verifying numeric claims against the extracted source text."""

from __future__ import annotations

import re

from models import ConcallSummary, KeyMetric

NUMBER_TOKEN_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _normalize_numeric_corpus(text: str) -> tuple[str, set[str]]:
    """Build comma-free text and a set of normalized numeric tokens for fast lookup."""
    no_commas = re.sub(r"(?<=\d),(?=\d)", "", text)
    tokens: set[str] = set()
    for raw in NUMBER_TOKEN_RE.findall(no_commas):
        tokens.add(raw)
        # Also normalize trailing decimals like '12.50' -> '12.5' and '12.0' -> '12'.
        if "." in raw:
            trimmed = raw.rstrip("0").rstrip(".")
            if trimmed:
                tokens.add(trimmed)
    return no_commas, tokens


def metric_numbers_appear_in_source(value: str, source_no_commas: str, source_tokens: set[str]) -> bool:
    """Return True if every numeric token in metric.value actually appears in source text."""
    value_no_commas = re.sub(r"(?<=\d),(?=\d)", "", value)
    nums = NUMBER_TOKEN_RE.findall(value_no_commas)
    if not nums:
        # Non-numeric qualitative metric (e.g. 'Stable'): require non-empty string.
        return bool(value.strip())

    for num in nums:
        variants = {num}
        if "." in num:
            trimmed = num.rstrip("0").rstrip(".")
            if trimmed:
                variants.add(trimmed)
        if not any((v in source_tokens) or (v in source_no_commas) for v in variants):
            return False
    return True


def verify_and_filter_metrics(summary: ConcallSummary, source_text: str) -> ConcallSummary:
    """Drop key_metrics whose numbers cannot be traced back to source_text, logging warnings."""
    source_no_commas, source_tokens = _normalize_numeric_corpus(source_text)
    verified: list[KeyMetric] = []
    warnings: list[str] = list(summary.faithfulness_warnings)

    for metric in summary.key_metrics:
        ok = metric_numbers_appear_in_source(metric.value, source_no_commas, source_tokens)
        if ok:
            metric.verified_in_source = True
            verified.append(metric)
        else:
            warnings.append(
                f"Dropped unverified metric '{metric.metric}: {metric.value}' (number not found in transcript)"
            )

    summary.key_metrics = verified
    summary.faithfulness_warnings = warnings
    return summary
