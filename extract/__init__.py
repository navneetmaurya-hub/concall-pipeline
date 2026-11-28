"""Stage 2: Multi-column PDF extraction, header/footer removal, speaker normalization, and Q&A split."""

from extract.pdf_extractor import TranscriptExtractor, extract_transcript_from_pdf
from extract.xbrl import parse_xbrl_metadata

__all__ = ["TranscriptExtractor", "extract_transcript_from_pdf", "parse_xbrl_metadata"]
