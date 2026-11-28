"""Bonus: OCR fallback for scanned / image-only PDFs (needs the tesseract binary)."""
from __future__ import annotations

import io
import logging
from pathlib import Path

import pymupdf as fitz  # PyMuPDF

log = logging.getLogger("extract.ocr")


def ocr_pages(path: Path, dpi: int = 200) -> list[str]:
    try:
        import pytesseract
        from PIL import Image
    except ImportError as e:
        raise RuntimeError("OCR needs `pytesseract` + `pillow` and the tesseract binary") from e
    out: list[str] = []
    with fitz.open(path) as doc:
        for i, page in enumerate(doc):
            pix = page.get_pixmap(dpi=dpi)
            img = Image.open(io.BytesIO(pix.tobytes("png")))
            out.append(pytesseract.image_to_string(img))
            log.info("OCR page %d/%d", i + 1, len(doc))
    return out
