"""Shared data models: exchange announcements and the summary schema."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


@dataclass
class Announcement:
    """Normalised announcement, identical shape for NSE and BSE."""

    source: str  # "NSE" | "BSE"
    ext_id: str  # exchange-side unique id (or hash of the attachment url)
    symbol: str
    scrip_code: str
    company: str
    subject: str
    category: str
    published: datetime
    pdf_url: Optional[str]
    kind: str = ""  # "transcript" | "audio" (set by classifier)


# ----------------------------- summary schema -----------------------------
class SegmentNote(BaseModel):
    segment: str
    notes: str


class Metric(BaseModel):
    metric: str
    value: str
    context: str = ""
    evidence_quote: str = ""  # added vs. the base schema: lets a reader verify the claim


class QAItem(BaseModel):
    question: str
    answer: str
    asked_by: str = "Unknown"


class Sentiment(BaseModel):
    score: float = 0.0  # -1 (very cautious) .. +1 (very confident)
    label: str = "neutral"
    rationale: str = ""


class Summary(BaseModel):
    # identity / provenance (base schema + extras)
    filing_id: str = ""
    company: str = ""
    scrip_code: str = ""
    nse_symbol: str = ""
    quarter: str = ""
    call_date: str = ""
    source: str = ""
    source_url: str = ""
    pdf_sha256: str = ""
    # content
    tldr: list[str] = Field(default_factory=list)
    management_commentary: list[str] = Field(default_factory=list)
    guidance: list[str] = Field(default_factory=list)
    segment_performance: list[SegmentNote] = Field(default_factory=list)
    key_metrics: list[Metric] = Field(default_factory=list)
    notable_qa: list[QAItem] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    sentiment: Sentiment = Field(default_factory=Sentiment)
    # quality / processing info
    warnings: list[str] = Field(default_factory=list)
    model: str = ""
    chunks_processed: int = 0
    ocr_used: bool = False
    processed_at: str = ""
