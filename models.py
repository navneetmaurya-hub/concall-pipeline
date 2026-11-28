"""Pydantic data models shared across watcher, extract, summarize, and serve."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class FilingCandidate(BaseModel):
    """Normalized corporate announcement record returned by NSE/BSE pollers."""

    source: Literal["NSE", "BSE", "REPLAY"]
    raw_id: str
    company: str
    normalized_company: str
    nse_symbol: str
    scrip_code: str
    subject: str
    category: str = ""
    attachment_url: Optional[str] = None
    xbrl_url: Optional[str] = None
    is_pdf: bool = False
    is_pending_transcript: bool = False
    call_date: str = "unknown"  # YYYY-MM-DD when parseable
    quarter: str = "unknown"    # e.g. Q2FY27
    announced_at: str = ""

    @property
    def dedup_key(self) -> str:
        """Cross-exchange key so NSE + BSE postings of the same call collapse to one record."""
        return f"{self.normalized_company}|{self.call_date}|{self.quarter}"


class ExtractedTranscript(BaseModel):
    """Cleaned text and section split produced by Stage 2."""

    filing_id: int
    company: str
    nse_symbol: str
    scrip_code: str
    quarter: str
    call_date: str
    source: str
    source_url: str
    page_count: int
    used_ocr: bool = False
    xbrl_metadata: dict[str, str] = Field(default_factory=dict)
    cleaned_text: str
    prepared_remarks: str = ""
    qa_section: str = ""
    speakers: list[str] = Field(default_factory=list)


class SegmentPerformance(BaseModel):
    segment: str
    notes: str


class KeyMetric(BaseModel):
    metric: str
    value: str
    context: str = ""
    verified_in_source: bool = True


class NotableQA(BaseModel):
    question: str
    answer: str
    asked_by: Optional[str] = None


class ManagementTone(BaseModel):
    label: str = "neutral"
    score: float = 0.0
    evidence: str = ""


class ChunkExtraction(BaseModel):
    """Intermediate MAP output extracted from a single transcript chunk."""

    management_commentary: list[str] = Field(default_factory=list)
    guidance: list[str] = Field(default_factory=list)
    segment_performance: list[SegmentPerformance] = Field(default_factory=list)
    key_metrics: list[KeyMetric] = Field(default_factory=list)
    notable_qa: list[NotableQA] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    tone_clues: list[str] = Field(default_factory=list)


class ConcallSummary(BaseModel):
    """Final structured concall summary streamed over REST and WebSocket."""

    id: Optional[int] = None
    filing_id: Optional[int] = None
    company: str
    scrip_code: str
    nse_symbol: str
    quarter: str
    call_date: str
    source: str
    source_url: str
    tldr: list[str] = Field(default_factory=list)
    management_commentary: list[str] = Field(default_factory=list)
    guidance: list[str] = Field(default_factory=list)
    segment_performance: list[SegmentPerformance] = Field(default_factory=list)
    key_metrics: list[KeyMetric] = Field(default_factory=list)
    notable_qa: list[NotableQA] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    tone: ManagementTone = Field(default_factory=ManagementTone)
    faithfulness_warnings: list[str] = Field(default_factory=list)
    created_at: str = Field(default_factory=utc_now_iso)

    @field_validator("tldr")
    @classmethod
    def clamp_tldr(cls, items: list[str]) -> list[str]:
        cleaned = [item.strip() for item in items if item and item.strip()]
        return cleaned[:5]
