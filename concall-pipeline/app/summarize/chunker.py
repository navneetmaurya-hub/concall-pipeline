"""Split speaker turns into chunks that fit an LLM context, never cutting a turn in half
(unless a single turn is itself huge). One turn of overlap keeps Q -> A pairs together."""
from __future__ import annotations

import re

from ..extract.speakers import Turn


def _fmt(t: Turn) -> str:
    return f"[{t.role}] {t.speaker}: {t.text}"


def _split_long(t: Turn, max_chars: int) -> list[Turn]:
    if len(_fmt(t)) <= max_chars:
        return [t]
    sentences = re.split(r"(?<=[.!?])\s+", t.text)
    parts, cur = [], ""
    for s in sentences:
        if len(cur) + len(s) + 1 > max_chars - 200 and cur:
            parts.append(cur)
            cur = ""
        cur += (" " if cur else "") + s
    if cur:
        parts.append(cur)
    return [Turn(t.speaker, t.role, t.section, p) for p in parts]


def chunk_turns(turns: list[Turn], max_chars: int, overlap_turns: int = 1) -> list[str]:
    flat: list[Turn] = []
    for t in turns:
        flat.extend(_split_long(t, max_chars))

    chunks: list[str] = []
    cur: list[Turn] = []
    size = 0
    for t in flat:
        line_len = len(_fmt(t)) + 1
        if cur and size + line_len > max_chars:
            chunks.append(_render(cur))
            cur = cur[-overlap_turns:] if overlap_turns else []
            size = sum(len(_fmt(x)) + 1 for x in cur)
        cur.append(t)
        size += line_len
    if cur:
        chunks.append(_render(cur))
    return chunks


def _render(turns: list[Turn]) -> str:
    out, last_section = [], None
    for t in turns:
        if t.section != last_section:
            out.append("== PREPARED REMARKS ==" if t.section == "prepared" else "== Q&A SESSION ==")
            last_section = t.section
        out.append(_fmt(t))
    return "\n".join(out)
