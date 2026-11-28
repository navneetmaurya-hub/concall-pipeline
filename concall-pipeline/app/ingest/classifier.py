"""Decide whether an announcement is a concall transcript (vs the hundreds of other filings)."""
from __future__ import annotations

from typing import Optional

from ..models import Announcement

TRANSCRIPT = "transcript"
AUDIO = "audio"


def classify(ann: Announcement) -> Optional[str]:
    """Return 'transcript', 'audio' (recording only, transcript not up yet) or None."""
    text = f"{ann.subject} {ann.category}".lower()
    if "transcript" in text:
        # a transcript without a PDF is useless to us
        return TRANSCRIPT if ann.pdf_url else None
    if ("audio" in text or "recording" in text) and ("call" in text or "meet" in text or "conference" in text):
        return AUDIO
    return None
