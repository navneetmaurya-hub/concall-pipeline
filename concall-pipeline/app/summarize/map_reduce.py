"""Long-transcript strategy: MAP (extract grounded facts per chunk) -> REDUCE (merge into schema)
-> VERIFY (drop/flag anything not traceable to the transcript)."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from ..extract import Extracted
from ..models import Metric, QAItem, SegmentNote, Sentiment, Summary
from .chunker import chunk_turns
from .grounding import norm, numbers_in, numbers_supported, quote_supported, unsupported_numbers
from .llm import LLMError, LLMProvider

log = logging.getLogger("summarize")

SYSTEM = (
    "You are a meticulous equity-research assistant summarising Indian company earnings-call "
    "transcripts. Use ONLY information present in the text you are given. Never add outside "
    "knowledge, never estimate or compute numbers that were not stated, never guess. If something "
    "is not in the text, leave it out. Respond with ONE JSON object and nothing else."
)

MAP_PROMPT = """TASK: MAP
Company: {company} | Quarter: {quarter} | Excerpt {i} of {n} of the call transcript.

Extract facts from the excerpt. Every item MUST include "quote": an EXACT verbatim snippet
(max 200 characters) copied from the excerpt that supports it. Copy numbers exactly as written.
Return JSON with these keys (use [] when nothing applies):
{{
 "commentary": [{{"text": "...", "quote": "..."}}],            // management highlights, tone
 "guidance":   [{{"text": "...", "quote": "..."}}],            // forward-looking statements, targets
 "segments":   [{{"segment": "...", "notes": "...", "quote": "..."}}],
 "metrics":    [{{"metric": "...", "value": "...", "context": "...", "quote": "..."}}],
 "qa":         [{{"question": "...", "answer": "...", "asked_by": "<analyst name, firm if given>", "quote": "..."}}],
 "risks":      [{{"text": "...", "quote": "..."}}],            // concerns/headwinds flagged
 "tone":       [{{"observation": "...", "quote": "..."}}]      // confident/cautious signals
}}

<transcript>
{chunk}
</transcript>"""

REDUCE_PROMPT = """TASK: REDUCE
Company: {company} | Quarter: {quarter}.

Below are facts extracted (with supporting quotes) from every part of ONE earnings call.
Merge them into the final summary. Rules: use only these facts; do not introduce numbers that are
not in them; remove duplicates; keep it concise and useful for a busy analyst.
Return JSON:
{{
 "tldr": ["3-5 short lines an analyst can read in 20 seconds"],
 "management_commentary": ["..."],
 "guidance": ["..."],
 "segment_performance": [{{"segment": "...", "notes": "..."}}],
 "key_metrics": [{{"metric": "...", "value": "...", "context": "...", "evidence_quote": "<copy the quote>"}}],
 "notable_qa": [{{"question": "...", "answer": "...", "asked_by": "..."}}],   // the sharpest 4-6 exchanges
 "risks": ["..."],
 "sentiment": {{"score": <-1..1>, "label": "...", "rationale": "..."}}        // from the tone facts
}}

<facts>
{facts}
</facts>"""

CAPS = {"commentary": 30, "guidance": 30, "segments": 30, "metrics": 60, "qa": 25, "risks": 25, "tone": 15}


def _dicts(x) -> list[dict]:
    return [i for i in x if isinstance(i, dict)] if isinstance(x, list) else []


def _strs(x) -> list[str]:
    if isinstance(x, str):
        return [x]
    out = []
    for i in x if isinstance(x, list) else []:
        out.append(i if isinstance(i, str) else (i.get("text") or json.dumps(i)) if isinstance(i, dict) else str(i))
    return [s.strip() for s in out if s and s.strip()]


async def _map_chunk(provider: LLMProvider, chunk: str, meta: dict, i: int, n: int) -> tuple[dict, int]:
    raw = await provider.complete_json(
        SYSTEM, MAP_PROMPT.format(company=meta["company"], quarter=meta["quarter"], i=i, n=n, chunk=chunk))
    src_norm, src_nums = norm(chunk), numbers_in(chunk)
    kept: dict[str, list] = {}
    dropped = 0
    for key in CAPS:
        kept[key] = []
        for item in _dicts(raw.get(key)):
            if not quote_supported(str(item.get("quote", "")), src_norm):
                dropped += 1
                continue
            if key == "metrics" and not numbers_supported(str(item.get("value", "")), src_nums):
                dropped += 1
                continue
            kept[key].append(item)
    return kept, dropped


def _merge(parts: list[dict]) -> dict:
    merged: dict[str, list] = {k: [] for k in CAPS}
    seen: set[str] = set()
    for p in parts:
        for key in CAPS:
            for item in p.get(key, []):
                sig = key + norm(json.dumps({k: v for k, v in item.items() if k != "quote"}, sort_keys=True))[:120]
                if sig in seen or len(merged[key]) >= CAPS[key]:
                    continue
                seen.add(sig)
                item["quote"] = str(item.get("quote", ""))[:160]
                merged[key].append(item)
    return merged


def _verify(raw: dict, ex: Extracted, meta: dict) -> tuple[dict, list[str]]:
    """Final gate against the FULL transcript."""
    warnings: list[str] = []
    full_norm, full_nums = norm(ex.text), numbers_in(ex.text)
    analysts = {t.speaker for t in ex.turns if t.role == "Analyst"}

    def keep_grounded(lines: list[str], label: str) -> list[str]:
        out = []
        for l in lines:
            bad = unsupported_numbers(l, full_nums)
            if bad:
                warnings.append(f"dropped {label} line with numbers not in transcript: {', '.join(bad)}")
            else:
                out.append(l)
        return out

    tldr = _strs(raw.get("tldr"))
    for l in tldr:
        bad = unsupported_numbers(l, full_nums)
        if bad:
            warnings.append(f"tldr mentions numbers not found in transcript: {', '.join(bad)}")

    metrics = []
    for m in _dicts(raw.get("key_metrics")):
        if not m.get("metric") or not m.get("value"):
            continue
        if not numbers_supported(str(m["value"]), full_nums):
            warnings.append(f"dropped metric '{m['metric']}': value '{m['value']}' not found in transcript")
            continue
        quote = str(m.get("evidence_quote", ""))
        if quote and not quote_supported(quote, full_norm):
            quote = ""
        metrics.append(Metric(metric=str(m["metric"]), value=str(m["value"]),
                              context=str(m.get("context", "")), evidence_quote=quote))

    qa = []
    for q in _dicts(raw.get("notable_qa")):
        if not q.get("question") or not q.get("answer"):
            continue
        who = str(q.get("asked_by") or "Unknown")
        if analysts and not any(norm(who.split(",")[0]) in norm(a) or norm(a) in norm(who) for a in analysts):
            who = f"{who} (unverified)"
        if unsupported_numbers(str(q["answer"]), full_nums):
            warnings.append("dropped a Q&A item whose answer contained numbers not in transcript")
            continue
        qa.append(QAItem(question=str(q["question"]), answer=str(q["answer"]), asked_by=who))

    segs = [SegmentNote(segment=str(s.get("segment", "")), notes=str(s.get("notes", "")))
            for s in _dicts(raw.get("segment_performance")) if s.get("segment") and s.get("notes")
            and numbers_supported(str(s.get("notes")), full_nums)]

    sent_raw = raw.get("sentiment") if isinstance(raw.get("sentiment"), dict) else {}
    try:
        score = max(-1.0, min(1.0, float(sent_raw.get("score", 0))))
    except (TypeError, ValueError):
        score = 0.0

    out = {
        "tldr": tldr,
        "management_commentary": keep_grounded(_strs(raw.get("management_commentary")), "commentary"),
        "guidance": keep_grounded(_strs(raw.get("guidance")), "guidance"),
        "risks": keep_grounded(_strs(raw.get("risks")), "risk"),
        "key_metrics": metrics, "notable_qa": qa, "segment_performance": segs,
        "sentiment": Sentiment(score=score, label=str(sent_raw.get("label", "neutral")),
                               rationale=str(sent_raw.get("rationale", ""))),
    }
    return out, warnings


async def summarize(provider: LLMProvider, ex: Extracted, meta: dict, chunk_chars: int) -> Summary:
    chunks = chunk_turns(ex.turns, chunk_chars)
    log.info("%s: %d chars -> %d chunk(s)", meta["company"], len(ex.text), len(chunks))

    parts, failures, dropped = [], 0, 0
    for i, chunk in enumerate(chunks, 1):
        try:
            kept, d = await _map_chunk(provider, chunk, meta, i, len(chunks))
            parts.append(kept)
            dropped += d
        except LLMError as e:
            failures += 1
            log.error("map failed for chunk %d/%d: %s", i, len(chunks), e)
    if not parts:
        raise LLMError("all chunks failed during MAP stage")

    merged = _merge(parts)
    facts = json.dumps(merged, ensure_ascii=False)
    raw = await provider.complete_json(
        SYSTEM, REDUCE_PROMPT.format(company=meta["company"], quarter=meta["quarter"], facts=facts))
    body, warnings = _verify(raw, ex, meta)

    if failures:
        warnings.insert(0, f"{failures} of {len(chunks)} chunk(s) failed - summary may be incomplete")
    if dropped:
        warnings.append(f"{dropped} extracted item(s) dropped in MAP stage (quote/number not found in source)")
    if ex.quarter_inferred:
        warnings.append("quarter inferred from filing date (not stated in transcript)")
    if ex.ocr_used:
        warnings.append("transcript text came from OCR - numbers may contain recognition errors")
    if not body["tldr"]:
        warnings.append("model returned no TL;DR")

    return Summary(
        filing_id=meta["filing_id"], company=meta["company"], scrip_code=meta["scrip_code"],
        nse_symbol=meta["symbol"], quarter=ex.quarter, call_date=ex.call_date, source=meta["source"],
        source_url=meta["source_url"], pdf_sha256=meta["sha"], warnings=warnings, model=provider.model,
        chunks_processed=len(chunks) - failures, ocr_used=ex.ocr_used,
        processed_at=datetime.now(timezone.utc).isoformat(timespec="seconds"), **body)
