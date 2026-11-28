"""Map-reduce concall summarizer with Pydantic validation, 1-retry JSON repair, and Markdown output."""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Type, TypeVar

from pydantic import BaseModel, ValidationError

from config import Settings, settings
from models import ChunkExtraction, ConcallSummary, ExtractedTranscript
from summarize.chunker import chunk_transcript
from summarize.faithfulness import verify_and_filter_metrics
from summarize.providers import LLMProvider, get_llm_provider

logger = logging.getLogger(__name__)
M = TypeVar("M", bound=BaseModel)

MAP_SYSTEM_PROMPT = """You are a strict financial analyst extracting facts from one chunk of an earnings conference call transcript.
RULES:
1. Use ONLY information explicitly stated in the provided transcript chunk.
2. NEVER invent, estimate, extrapolate, or recalculate numbers. Quote every figure, currency, percentage, and unit verbatim as stated.
3. If a category has no items in this chunk, return an empty list []. Use null when asked_by is unknown.
4. Output valid JSON matching exactly this schema:
{
  "management_commentary": ["short factual bullet"],
  "guidance": ["explicit forward-looking outlook or target stated by management"],
  "segment_performance": [{"segment": "segment name", "notes": "factual notes with exact numbers"}],
  "key_metrics": [{"metric": "metric name", "value": "exact number/unit as spoken", "context": "brief context"}],
  "notable_qa": [{"question": "concise question", "answer": "concise factual answer", "asked_by": "analyst name or null"}],
  "risks": ["explicit risk, headwind, or challenge mentioned"],
  "tone_clues": ["brief quote or observation on management tone"]
}"""

REDUCE_SYSTEM_PROMPT = """You are a senior equity research editor merging chunk-level extractions from a single earnings concall into one concise, faithful final summary.
RULES:
1. Use ONLY the provided extracted facts. Do NOT invent any new facts or numbers.
2. Quote every metric value exactly as provided in the extracted facts.
3. De-duplicate overlapping bullets across chunks.
4. Write 3 to 5 crisp TL;DR lines covering headline performance, key drivers, and outlook.
5. Synthesize management tone: label one of ("optimistic", "cautiously optimistic", "neutral", "cautious", "defensive"), score from -1.0 to 1.0, and cite brief factual evidence.
6. Output valid JSON matching exactly this schema:
{
  "tldr": ["3 to 5 short lines"],
  "management_commentary": ["merged non-redundant points"],
  "guidance": ["merged guidance points, or [] if none given"],
  "segment_performance": [{"segment": "...", "notes": "..."}],
  "key_metrics": [{"metric": "...", "value": "...", "context": "..."}],
  "notable_qa": [{"question": "...", "answer": "...", "asked_by": "name or null"}],
  "risks": ["merged risks/headwinds"],
  "tone": {"label": "...", "score": 0.0, "evidence": "..."}
}"""


def _strip_json_fences(raw: str) -> str:
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


def _parse_with_one_retry(
    provider: LLMProvider,
    system_prompt: str,
    user_prompt: str,
    model_cls: Type[M],
    *,
    label: str,
) -> M:
    """Validate LLM output against a Pydantic model, retrying once if JSON is invalid."""
    raw = provider.complete_json(system_prompt, user_prompt)
    cleaned = _strip_json_fences(raw)
    try:
        return model_cls.model_validate_json(cleaned)
    except ValidationError as exc:
        logger.warning("Invalid JSON from LLM on %s (%s); retrying once.", label, exc.errors()[:1])
        repair_prompt = (
            f"Your previous response failed JSON schema validation:\n{exc}\n\n"
            f"Previous output:\n{cleaned[:4000]}\n\n"
            "Fix the JSON so it strictly matches the required schema and return ONLY valid JSON."
        )
        raw_retry = provider.complete_json(system_prompt, repair_prompt)
        return model_cls.model_validate_json(_strip_json_fences(raw_retry))


class _ReducePayload(BaseModel):
    tldr: list[str] = []
    management_commentary: list[str] = []
    guidance: list[str] = []
    segment_performance: list[dict] = []
    key_metrics: list[dict] = []
    notable_qa: list[dict] = []
    risks: list[str] = []
    tone: dict = {}


def render_markdown(summary: ConcallSummary) -> str:
    """Render a ConcallSummary into clean human-readable Markdown."""
    lines = [
        f"# {summary.company} ({summary.nse_symbol}) — {summary.quarter} Earnings Concall Summary",
        "",
        f"- **Call Date:** {summary.call_date} | **BSE Scrip:** {summary.scrip_code} | **Source:** {summary.source}",
        f"- **Source URL:** {summary.source_url}",
        f"- **Management Tone:** `{summary.tone.label}` (score: {summary.tone.score:+.2f}) — {summary.tone.evidence}",
        "",
        "## TL;DR",
    ]
    for item in summary.tldr:
        lines.append(f"- {item}")

    if summary.key_metrics:
        lines.extend(["", "## Key Metrics", "| Metric | Value | Context | Verified |", "|---|---|---|---|"])
        for m in summary.key_metrics:
            ctx = m.context.replace("|", "/")
            val = m.value.replace("|", "/")
            lines.append(f"| {m.metric} | {val} | {ctx} | {'Yes' if m.verified_in_source else 'Flagged'} |")

    if summary.guidance:
        lines.extend(["", "## Guidance & Outlook"])
        lines.extend(f"- {g}" for g in summary.guidance)

    if summary.management_commentary:
        lines.extend(["", "## Management Commentary"])
        lines.extend(f"- {c}" for c in summary.management_commentary)

    if summary.segment_performance:
        lines.extend(["", "## Segment Performance"])
        lines.extend(f"- **{s.segment}:** {s.notes}" for s in summary.segment_performance)

    if summary.notable_qa:
        lines.extend(["", "## Notable Q&A"])
        for qa in summary.notable_qa:
            asker = f" ({qa.asked_by})" if qa.asked_by else ""
            lines.append(f"- **Q{asker}:** {qa.question}")
            lines.append(f"  - **A:** {qa.answer}")

    if summary.risks:
        lines.extend(["", "## Risks & Headwinds"])
        lines.extend(f"- {r}" for r in summary.risks)

    if summary.faithfulness_warnings:
        lines.extend(["", "## Faithfulness Warnings"])
        lines.extend(f"- {w}" for w in summary.faithfulness_warnings)

    lines.append("")
    return "\n".join(lines)


class ConcallSummarizer:
    """Runs Map-Reduce summarization + number faithfulness verification."""

    def __init__(self, provider: LLMProvider | None = None, cfg: Settings = settings) -> None:
        self.cfg = cfg
        self.cfg.summary_dir.mkdir(parents=True, exist_ok=True)
        self.provider = provider or get_llm_provider(cfg)

    def summarize(self, transcript: ExtractedTranscript) -> tuple[ConcallSummary, str]:
        chunks = chunk_transcript(transcript.cleaned_text)
        if not chunks:
            raise ValueError("Cannot summarize empty transcript text.")

        logger.info(
            "Summarizing %s (%s) in %d chunk(s)...",
            transcript.nse_symbol,
            transcript.quarter,
            len(chunks),
        )

        chunk_outputs: list[ChunkExtraction] = []
        for idx, chunk in enumerate(chunks, start=1):
            user_prompt = (
                f"Company: {transcript.company} ({transcript.nse_symbol})\n"
                f"Quarter: {transcript.quarter} | Call Date: {transcript.call_date}\n"
                f"Chunk {idx} of {len(chunks)}:\n\n{chunk}"
            )
            extracted_chunk = _parse_with_one_retry(
                self.provider,
                MAP_SYSTEM_PROMPT,
                user_prompt,
                ChunkExtraction,
                label=f"{transcript.nse_symbol}-chunk-{idx}",
            )
            chunk_outputs.append(extracted_chunk)

        merged_input = json.dumps([c.model_dump() for c in chunk_outputs], indent=2)
        reduce_user_prompt = (
            f"Company: {transcript.company} ({transcript.nse_symbol})\n"
            f"Quarter: {transcript.quarter} | Call Date: {transcript.call_date}\n"
            f"Chunk extractions ({len(chunk_outputs)} total):\n\n{merged_input}"
        )
        reduced = _parse_with_one_retry(
            self.provider,
            REDUCE_SYSTEM_PROMPT,
            reduce_user_prompt,
            _ReducePayload,
            label=f"{transcript.nse_symbol}-reduce",
        )

        summary = ConcallSummary(
            filing_id=transcript.filing_id,
            company=transcript.company,
            scrip_code=transcript.scrip_code,
            nse_symbol=transcript.nse_symbol,
            quarter=transcript.quarter,
            call_date=transcript.call_date,
            source=transcript.source,
            source_url=transcript.source_url,
            **reduced.model_dump(),
        )
        summary = verify_and_filter_metrics(summary, transcript.cleaned_text)
        markdown_text = render_markdown(summary)

        stem = f"{summary.nse_symbol}_{transcript.filing_id}"
        (self.cfg.summary_dir / f"{stem}.json").write_text(summary.model_dump_json(indent=2), encoding="utf-8")
        (self.cfg.summary_dir / f"{stem}.md").write_text(markdown_text, encoding="utf-8")
        return summary, markdown_text
