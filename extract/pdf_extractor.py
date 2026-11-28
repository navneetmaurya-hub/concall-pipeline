"""Stage 2 PDF extractor: multi-column ordering, header/footer removal, speaker split, OCR fallback."""

from __future__ import annotations

import io
import logging
import re
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Any, Optional

import pymupdf

from config import Settings, settings
from extract.xbrl import extract_cover_metadata, parse_xbrl_metadata
from models import ExtractedTranscript

logger = logging.getLogger(__name__)

# Matches bare page numbers or 'Page 3 of 28' lines.
PAGE_NUM_RE = re.compile(r"^\s*(?:page\s*)?\d{1,3}(?:\s*(?:of|/)\s*\d{1,3})?\s*$", re.IGNORECASE)

# Matches speaker labels at start of line, e.g., 'Moderator:', 'Dilip Shanghvi:', 'Operator -'.
SPEAKER_LINE_RE = re.compile(
    r"^(?P<speaker>(?:Moderator|Operator|Management|Host|Analyst|[A-Z][A-Za-z.\s\-]{1,45}))\s*:\s*(?P<rest>.*)$"
)

# Cues that mark the transition from management prepared remarks into Q&A.
QA_START_PATTERNS = (
    re.compile(r"\bquestion[- ]and[- ]answer\s+session\b", re.IGNORECASE),
    re.compile(r"\bquestions?\s+and\s+answers?\b", re.IGNORECASE),
    re.compile(r"\bwe\s+will\s+now\s+begin\s+the\s+question", re.IGNORECASE),
    re.compile(r"\bopen\s+the\s+(?:floor|lines?)\s+for\s+questions\b", re.IGNORECASE),
    re.compile(r"\b(?:your|our|the)\s+first\s+question\s+(?:comes|is)\s+from\b", re.IGNORECASE),
    re.compile(r"\bfirst\s+question\s+from\s+the\s+line\s+of\b", re.IGNORECASE),
)


def _normalize_unicode(text: str) -> str:
    """Resolve PDF ligatures (fi, fl, ffi) and normalize line endings."""
    text = unicodedata.normalize("NFKC", text)
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\u00a0", " ")


def _extract_page_text_layout_aware(page: pymupdf.Page) -> tuple[str, bool]:
    """Extract text from one page handling 2-column layouts, with OCR fallback if empty."""
    blocks = page.get_text("blocks")
    text_blocks = [b for b in blocks if len(b) >= 7 and b[6] == 0 and str(b[4]).strip()]

    if text_blocks:
        page_w = page.rect.width or 595.0
        mid = page_w * 0.5
        left = [b for b in text_blocks if b[2] <= mid + 15]
        right = [b for b in text_blocks if b[0] >= mid - 15]

        # Treat as 2-column only when both halves contain substantial independent blocks.
        if len(left) >= 2 and len(right) >= 2 and (len(left) + len(right)) >= len(text_blocks) * 0.75:
            left_sorted = sorted(left, key=lambda b: (round(b[1], 1), round(b[0], 1)))
            right_sorted = sorted(right, key=lambda b: (round(b[1], 1), round(b[0], 1)))
            middle = [b for b in text_blocks if b not in left and b not in right]
            middle_sorted = sorted(middle, key=lambda b: (round(b[1], 1), round(b[0], 1)))
            ordered = middle_sorted + left_sorted + right_sorted
        else:
            ordered = sorted(text_blocks, key=lambda b: (round(b[1], 1), round(b[0], 1)))

        joined = "\n".join(str(b[4]).strip() for b in ordered)
        if len(joined.strip()) >= 30:
            return joined, False

    # Fallback: OCR via pytesseract when a page appears scanned (no extractable text).
    try:
        import pytesseract
        from PIL import Image

        pix = page.get_pixmap(dpi=200)
        img = Image.open(io.BytesIO(pix.tobytes("png")))
        ocr_text = pytesseract.image_to_string(img)
        if ocr_text.strip():
            return ocr_text, True
    except Exception as exc:
        logger.debug("OCR fallback unavailable or failed on page %d: %s", page.number + 1, exc)

    return page.get_text("text") or "", False


def _line_signature(line: str) -> str:
    """Replace digits with '#' so 'Page 1 of 28' and 'Page 2 of 28' share one signature."""
    collapsed = re.sub(r"\s+", " ", line.strip())
    return re.sub(r"\d+", "#", collapsed).lower()


def strip_repeated_headers_footers(pages_text: list[str]) -> list[str]:
    """Detect and drop lines repeating across pages (headers, footers, page numbers)."""
    total_pages = len(pages_text)
    if total_pages < 3:
        return [
            "\n".join(ln for ln in p.splitlines() if not PAGE_NUM_RE.match(ln))
            for p in pages_text
        ]

    # Count distinct pages each normalized short line appears on.
    page_freq: Counter[str] = Counter()
    for page_txt in pages_text:
        seen_on_page: set[str] = set()
        for raw_line in page_txt.splitlines():
            stripped = raw_line.strip()
            if not stripped or len(stripped) > 160:
                continue
            sig = _line_signature(stripped)
            if sig and sig not in seen_on_page:
                seen_on_page.add(sig)
                page_freq[sig] += 1

    threshold = max(3, int(total_pages * 0.35))
    repeated_sigs = {sig for sig, count in page_freq.items() if count >= threshold}

    cleaned_pages: list[str] = []
    for page_txt in pages_text:
        kept: list[str] = []
        for raw_line in page_txt.splitlines():
            stripped = raw_line.strip()
            if not stripped:
                kept.append("")
                continue
            if PAGE_NUM_RE.match(stripped):
                continue
            if _line_signature(stripped) in repeated_sigs:
                continue
            kept.append(raw_line)
        cleaned_pages.append("\n".join(kept))
    return cleaned_pages


def _detect_management_names(head_text: str) -> set[str]:
    """Parse names listed under 'Corporate Participants' / 'Management' on cover pages."""
    names: set[str] = set()
    block_match = re.search(
        r"(?:CORPORATE PARTICIPANTS|MANAGEMENT(?:\s+PARTICIPANTS)?)\s*:?(.*?)(?:ANALYSTS|JOURNALISTS|MODERATOR\s*:|CONFERENCE CALL PARTICIPANTS)",
        head_text,
        re.IGNORECASE | re.DOTALL,
    )
    if not block_match:
        return names

    for raw_line in block_match.group(1).splitlines():
        line = raw_line.strip(" \t-•")
        # Short title-cased lines of 2-4 words usually represent participant names.
        if 4 <= len(line) <= 45 and not any(
            role in line.lower()
            for role in ("officer", "president", "director", "chairman", "head", "chief", "limited", "ltd")
        ):
            words = line.split()
            if 2 <= len(words) <= 4 and all(w[0].isupper() for w in words if w):
                names.add(line.lower())
    return names


def normalize_speakers(text: str) -> tuple[str, list[str]]:
    """Normalize speaker turn prefixes and return (normalized_text, ordered_speakers)."""
    mgmt_names = _detect_management_names(text[:5000])
    out_lines: list[str] = []
    speakers_seen: dict[str, None] = {}

    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            out_lines.append("")
            continue

        match = SPEAKER_LINE_RE.match(stripped)
        if match:
            speaker = re.sub(r"\s+", " ", match.group("speaker").strip())
            rest = match.group("rest").strip()
            lower = speaker.lower()

            # Reject common cover-letter / metadata prefixes rather than actual speakers.
            if lower in (
                "website", "email", "e-mail", "tel", "tel.", "fax", "cin", "sub", "note",
                "http", "https", "date", "encl", "subject", "ref", "scrip symbol",
                "scrip code", "membership no", "icsi membership no.", "corporate participants",
                "registered office", "msil", "dear sir", "dear sirs",
            ) or len(speaker.split()) > 6:
                out_lines.append(stripped)
                continue

            if lower in ("operator", "moderator", "host"):
                label = "Moderator"
            elif lower in mgmt_names:
                label = f"Management ({speaker})"
            else:
                label = speaker

            speakers_seen.setdefault(label, None)
            # Add blank line before each speaker turn so chunker can split cleanly at turns.
            if out_lines and out_lines[-1] != "":
                out_lines.append("")
            out_lines.append(f"{label}: {rest}" if rest else f"{label}:")
        else:
            out_lines.append(stripped)

    collapsed = re.sub(r"\n{3,}", "\n\n", "\n".join(out_lines)).strip()
    return collapsed, list(speakers_seen.keys())


def split_prepared_and_qa(cleaned_text: str) -> tuple[str, str]:
    """Split transcript into (prepared_remarks, qa_section) using moderator/Q&A markers."""
    best_idx: Optional[int] = None
    for pattern in QA_START_PATTERNS:
        m = pattern.search(cleaned_text)
        if m and (best_idx is None or m.start() < best_idx):
            best_idx = m.start()

    if best_idx is None:
        return cleaned_text, ""

    # Step back to the start of the paragraph/speaker turn containing the Q&A cue.
    turn_start = cleaned_text.rfind("\n\n", 0, best_idx)
    split_at = turn_start + 2 if turn_start != -1 else best_idx
    return cleaned_text[:split_at].strip(), cleaned_text[split_at:].strip()


def extract_transcript_from_pdf(
    pdf_path: Path,
    *,
    filing_id: int = 0,
    company: str = "",
    nse_symbol: str = "",
    scrip_code: str = "",
    quarter: str = "unknown",
    call_date: str = "unknown",
    source: str = "LOCAL",
    source_url: str = "",
    xbrl_path: Optional[Path] = None,
) -> ExtractedTranscript:
    """Extract, clean, normalize speakers, and split sections from a concall PDF."""
    doc = pymupdf.open(str(pdf_path))
    used_ocr = False
    raw_pages: list[str] = []

    try:
        for page in doc:
            page_txt, page_ocr = _extract_page_text_layout_aware(page)
            used_ocr = used_ocr or page_ocr
            raw_pages.append(_normalize_unicode(page_txt))
        page_count = len(doc)
    finally:
        doc.close()

    stripped_pages = strip_repeated_headers_footers(raw_pages)
    joined = "\n\n".join(p.strip() for p in stripped_pages if p.strip())
    cleaned_text, speakers = normalize_speakers(joined)
    prepared_remarks, qa_section = split_prepared_and_qa(cleaned_text)

    xbrl_meta = parse_xbrl_metadata(xbrl_path) if xbrl_path else {}
    cover_meta = extract_cover_metadata(cleaned_text)

    resolved_quarter = (
        xbrl_meta.get("quarter")
        or cover_meta.get("quarter")
        or (quarter if quarter != "unknown" else None)
        or "unknown"
    )
    resolved_date = (
        xbrl_meta.get("event_date")
        or cover_meta.get("call_date")
        or call_date
        or "unknown"
    )

    return ExtractedTranscript(
        filing_id=filing_id,
        company=xbrl_meta.get("company") or company,
        nse_symbol=xbrl_meta.get("nse_symbol") or nse_symbol,
        scrip_code=xbrl_meta.get("scrip_code") or scrip_code,
        quarter=resolved_quarter,
        call_date=resolved_date,
        source=source,
        source_url=source_url,
        page_count=page_count,
        used_ocr=used_ocr,
        xbrl_metadata=xbrl_meta,
        cleaned_text=cleaned_text,
        prepared_remarks=prepared_remarks,
        qa_section=qa_section,
        speakers=speakers,
    )


class TranscriptExtractor:
    """Stateful wrapper that saves extracted JSON and cleaned text to cache/extracted/."""

    def __init__(self, cfg: Settings = settings) -> None:
        self.cfg = cfg
        self.cfg.output_dir.mkdir(parents=True, exist_ok=True)

    def process_filing_row(self, filing: dict[str, Any]) -> tuple[ExtractedTranscript, Path]:
        pdf_path = Path(filing["pdf_path"])
        if not pdf_path.exists():
            raise FileNotFoundError(f"Cached PDF missing: {pdf_path}")

        extracted = extract_transcript_from_pdf(
            pdf_path,
            filing_id=int(filing["id"]),
            company=filing["company"],
            nse_symbol=filing["nse_symbol"],
            scrip_code=filing["scrip_code"],
            quarter=filing["quarter"],
            call_date=filing["call_date"],
            source=filing["source"],
            source_url=filing.get("source_url") or "",
        )
        if not extracted.cleaned_text.strip():
            raise ValueError(f"Extracted empty text from PDF: {pdf_path.name}")

        stem = f"{extracted.nse_symbol}_{extracted.filing_id}"
        json_path = self.cfg.output_dir / f"{stem}.json"
        txt_path = self.cfg.output_dir / f"{stem}.txt"
        json_path.write_text(extracted.model_dump_json(indent=2), encoding="utf-8")
        txt_path.write_text(extracted.cleaned_text, encoding="utf-8")
        logger.info(
            "Extracted %s (%d pages, %d chars, %d speakers, qa_chars=%d)",
            pdf_path.name,
            extracted.page_count,
            len(extracted.cleaned_text),
            len(extracted.speakers),
            len(extracted.qa_section),
        )
        return extracted, json_path
