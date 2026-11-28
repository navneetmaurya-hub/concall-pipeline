"""Single-function concall transcript filter and date/quarter normalizer."""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Literal, Optional

FilingKind = Literal["transcript", "pending_transcript", "ignore"]

CONCALL_CONTEXT_KEYWORDS = (
    "transcript",
    "earnings call",
    "concall",
    "con. call",
    "conference call",
    "investor call",
    "analyst / institutional investor meet",
    "analysts/institutional investor meet",
    "analyst / investor meet",
    "post earnings",
)

PENDING_KEYWORDS = (
    "link of recording",
    "audio recording",
    "video recording",
    "recording",
    "schedule of meet",
    "intimation",
    "outcome",
)


def classify_announcement(
    subject: str,
    category: str = "",
    attachment_url: Optional[str] = None,
    has_audio_link: bool = False,
) -> FilingKind:
    """Classify an exchange announcement into transcript, pending_transcript, or ignore.

    Kept intentionally in one readable function so inclusion/exclusion rules are easy to audit.
    """
    combined = f"{category} {subject}".lower()
    url_lower = (attachment_url or "").lower()
    has_pdf = ".pdf" in url_lower

    # Must match concall/investor-meet context; ignore dividend, AGM, board meeting noise.
    if not any(kw in combined for kw in CONCALL_CONTEXT_KEYWORDS):
        return "ignore"

    # Explicit transcript filing with a PDF attachment is ready to ingest.
    if "transcript" in combined and has_pdf:
        return "transcript"

    # Audio/recording or pre-call intimation without a transcript yet -> track for re-checking.
    if has_audio_link or any(kw in combined for kw in PENDING_KEYWORDS):
        return "pending_transcript"

    return "ignore"


def parse_announcement_date(raw_dt: str) -> str:
    """Normalize NSE ('14-Oct-2026 16:00:08') or BSE ('2026-10-14T15:55:38.44') dates to YYYY-MM-DD."""
    text = (raw_dt or "").strip()
    if not text:
        return "unknown"

    iso_match = re.match(r"^(\d{4}-\d{2}-\d{2})", text)
    if iso_match:
        return iso_match.group(1)

    for fmt in ("%d-%b-%Y %H:%M:%S", "%d-%b-%Y", "%d-%m-%Y %H:%M:%S", "%d-%m-%Y"):
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return "unknown"


def _month_year_to_indian_quarter(month: int, year: int) -> str:
    """Convert calendar month/year to Indian fiscal quarter (FY ends March 31)."""
    if 4 <= month <= 6:
        return f"Q1FY{(year + 1) % 100:02d}"
    if 7 <= month <= 9:
        return f"Q2FY{(year + 1) % 100:02d}"
    if 10 <= month <= 12:
        return f"Q3FY{(year + 1) % 100:02d}"
    return f"Q4FY{year % 100:02d}"


def infer_quarter(text: str, call_date: str = "unknown") -> str:
    """Extract fiscal quarter like Q2FY27 from text/filename, or infer from date."""
    # Allow embedded tokens like 'TranscriptQ2FY27' (no leading word boundary required).
    q_match = re.search(r"(Q[1-4])\s*[-_]?\s*FY\s*'?(\d{2,4})\b", text, re.IGNORECASE)
    if q_match:
        q = q_match.group(1).upper()
        yr = q_match.group(2)
        yr2 = yr[-2:] if len(yr) == 4 else yr
        return f"{q}FY{yr2}"

    # Fallback: transcripts filed within ~45 days after quarter-end cover that ended quarter
    # (e.g. Oct/early-Nov filings cover Jul-Sep -> Q2).
    if re.match(r"^\d{4}-\d{2}-\d{2}$", call_date):
        dt = datetime.strptime(call_date, "%Y-%m-%d") - timedelta(days=45)
        return _month_year_to_indian_quarter(dt.month, dt.year)

    return "unknown"
