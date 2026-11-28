"""Speaker-turn-aware text chunker for long (15-40+ page) concall transcripts."""

from __future__ import annotations

import re


def estimate_tokens(text: str) -> int:
    """Rough token estimate (~4 characters per token for English financial text)."""
    return max(1, len(text) // 4)


def chunk_transcript(
    text: str,
    *,
    target_chars: int = 13500,  # ~3,375 tokens
    overlap_chars: int = 1000,  # ~250 tokens overlap so cross-boundary Q&A keeps context
) -> list[str]:
    """Split transcript into overlapping chunks aligned to speaker turns ('\\n\\n')."""
    cleaned = text.strip()
    if not cleaned:
        return []
    if len(cleaned) <= target_chars:
        return [cleaned]

    # Speaker turns are separated by blank lines during Stage 2 normalization.
    turns = [t.strip() for t in re.split(r"\n{2,}", cleaned) if t.strip()]

    # If a single block lacks blank lines, fall back to sentence/line splits.
    expanded_units: list[str] = []
    for turn in turns:
        if len(turn) <= target_chars:
            expanded_units.append(turn)
        else:
            for line in turn.splitlines():
                line = line.strip()
                if not line:
                    continue
                if len(line) <= target_chars:
                    expanded_units.append(line)
                else:
                    for i in range(0, len(line), target_chars - overlap_chars):
                        expanded_units.append(line[i : i + target_chars])

    chunks: list[str] = []
    current: list[str] = []
    current_len = 0

    for unit in expanded_units:
        unit_len = len(unit) + 2
        if current and current_len + unit_len > target_chars:
            chunks.append("\n\n".join(current))
            # Keep trailing turns up to overlap_chars for continuity across chunks.
            overlap_units: list[str] = []
            overlap_len = 0
            for prev in reversed(current):
                if overlap_len + len(prev) + 2 > overlap_chars and overlap_units:
                    break
                overlap_units.insert(0, prev)
                overlap_len += len(prev) + 2
            current = overlap_units
            current_len = overlap_len

        current.append(unit)
        current_len += unit_len

    if current:
        chunks.append("\n\n".join(current))

    return chunks
