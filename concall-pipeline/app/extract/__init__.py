"""Stage 2: PDF -> clean text -> speaker turns (+ metadata)."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .cleaner import clean_pages
from .metadata import call_date_from_text, quarter_from_filing_date, quarter_from_text
from .ocr import ocr_pages
from .pdf_text import avg_chars_per_page, extract_pages
from .speakers import Turn, parse_turns

log = logging.getLogger("extract")
MIN_CHARS_PER_PAGE = 200  # below this we assume a scanned PDF and try OCR
MIN_TOTAL_CHARS = 1500


@dataclass
class Extracted:
    text: str
    turns: list[Turn]
    pages: int
    ocr_used: bool
    quarter: str
    call_date: str
    quarter_inferred: bool


class ExtractionError(RuntimeError):
    pass


def extract_document(path: Path, published: datetime, subject: str = "") -> Extracted:
    pages = extract_pages(path)
    ocr_used = False
    if avg_chars_per_page(pages) < MIN_CHARS_PER_PAGE:
        log.info("%s looks scanned (%.0f chars/page) - trying OCR", path.name, avg_chars_per_page(pages))
        try:
            pages = ocr_pages(path)
            ocr_used = True
        except Exception as e:  # noqa: BLE001
            raise ExtractionError(f"image-only PDF and OCR unavailable/failed: {e}") from e
    text = clean_pages(pages)
    if len(text) < MIN_TOTAL_CHARS:
        raise ExtractionError(f"extracted text too short ({len(text)} chars) - not a usable transcript")
    quarter = quarter_from_text(f"{subject}\n{text}")
    return Extracted(
        text=text,
        turns=parse_turns(text),
        pages=len(pages),
        ocr_used=ocr_used,
        quarter=quarter or quarter_from_filing_date(published),
        call_date=call_date_from_text(text, published),
        quarter_inferred=quarter is None,
    )
