"""Poller coordinating NSE + BSE discovery, dedup, PDF caching, backfill, and replay."""

from __future__ import annotations

import hashlib
import logging
import random
import re
import time
from pathlib import Path
from typing import Iterable, Optional

import httpx

from config import COMPANY_BY_SYMBOL, CompanyConfig, Settings, WATCHED_COMPANIES, settings
from db import PipelineDB
from models import FilingCandidate
from watcher.bse_client import BSEClient
from watcher.filters import infer_quarter
from watcher.nse_client import NSEClient
from watcher.resilience import retry_with_backoff

logger = logging.getLogger(__name__)


class FilingWatcher:
    """Watches NSE & BSE for concall transcripts, caches PDFs, and tracks state in SQLite."""

    def __init__(self, db: PipelineDB, cfg: Settings = settings) -> None:
        self.db = db
        self.cfg = cfg
        self.cfg.cache_dir.mkdir(parents=True, exist_ok=True)
        self.nse = NSEClient(timeout=cfg.request_timeout_seconds)
        self.bse = BSEClient(timeout=cfg.request_timeout_seconds)
        self._dl_client = httpx.Client(
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                ),
                "Accept": "application/pdf,*/*",
            },
            timeout=max(30.0, cfg.request_timeout_seconds),
            follow_redirects=True,
        )

    def close(self) -> None:
        self.nse.close()
        self.bse.close()
        self._dl_client.close()

    def _download_pdf(self, candidate: FilingCandidate) -> tuple[Path, str] | None:
        """Download PDF into cache/filings/, verify PDF magic bytes, and compute SHA-256."""
        if not candidate.attachment_url:
            return None

        urls_to_try = [candidate.attachment_url]
        # BSE occasionally serves older PDFs from AttachHis even when PDFFLAG=0 (or vice-versa).
        if "AttachLive/" in candidate.attachment_url:
            urls_to_try.append(candidate.attachment_url.replace("AttachLive/", "AttachHis/"))
        elif "AttachHis/" in candidate.attachment_url:
            urls_to_try.append(candidate.attachment_url.replace("AttachHis/", "AttachLive/"))

        headers = {}
        if candidate.source == "BSE":
            headers["Referer"] = "https://www.bseindia.com/"
        elif candidate.source == "NSE":
            headers["Referer"] = "https://www.nseindia.com/"

        pdf_bytes: bytes | None = None
        for url in urls_to_try:
            try:
                def _fetch(target: str = url) -> bytes:
                    resp = self._dl_client.get(target, headers=headers)
                    resp.raise_for_status()
                    return resp.content

                data = retry_with_backoff(_fetch, retries=2, label=f"PDF:{candidate.nse_symbol}")
                if data.startswith(b"%PDF"):
                    pdf_bytes = data
                    break
                logger.warning("URL did not return PDF bytes (%s): %s", candidate.nse_symbol, url)
            except Exception as exc:
                logger.debug("Download attempt failed for %s: %s", url, exc)

        if not pdf_bytes:
            return None

        digest = hashlib.sha256(pdf_bytes).hexdigest()
        filename = f"{candidate.nse_symbol}_{candidate.call_date}_{digest[:10]}.pdf"
        dest = self.cfg.cache_dir / filename
        if dest.exists():
            logger.info("Using cached PDF: %s", dest.name)
        else:
            dest.write_bytes(pdf_bytes)
            logger.info("Downloaded PDF (%d KB): %s", len(pdf_bytes) // 1024, dest.name)
        return dest, digest

    def ingest_candidate(self, candidate: FilingCandidate) -> Optional[int]:
        """Deduplicate, cache PDF if transcript, and return filing_id if ready for Stage 2."""
        existing = self.db.get_by_dedup_key(candidate.dedup_key)
        if existing and existing["status"] in ("downloaded", "extracted", "summarized", "duplicate"):
            logger.debug("Skipping already-seen filing %s (%s)", candidate.dedup_key, existing["status"])
            return None

        if candidate.is_pending_transcript:
            self.db.upsert_candidate(candidate, status="pending_transcript")
            logger.info(
                "Pending transcript recorded: %s %s (%s)",
                candidate.nse_symbol,
                candidate.call_date,
                candidate.subject[:70],
            )
            return None

        if not candidate.is_pdf or not candidate.attachment_url:
            return None

        filing_id = self.db.upsert_candidate(candidate, status="discovered")
        downloaded = self._download_pdf(candidate)
        if not downloaded:
            self.db.update_status(
                filing_id,
                "failed",
                error_message="Failed to download valid PDF",
                increment_attempts=True,
            )
            return None

        pdf_path, pdf_sha256 = downloaded
        is_new = self.db.mark_downloaded(filing_id, str(pdf_path), pdf_sha256)
        if not is_new:
            logger.info("Cross-exchange byte-duplicate skipped for %s (%s)", candidate.nse_symbol, pdf_sha256[:10])
            return None

        return filing_id

    def poll_companies(
        self,
        companies: Iterable[CompanyConfig] = WATCHED_COMPANIES,
        *,
        lookback_days: int = 14,
        max_bse_pages: int = 2,
    ) -> list[int]:
        """Poll NSE & BSE for the given companies and return newly downloaded filing IDs."""
        new_filing_ids: list[int] = []
        for company in companies:
            nse_items = self.nse.fetch_announcements(company, lookback_days=lookback_days)
            # Polite pause between exchange calls to avoid tripping rate limits.
            time.sleep(random.uniform(0.3, 0.7))
            bse_items = self.bse.fetch_announcements(
                company, lookback_days=lookback_days, max_pages=max_bse_pages
            )

            # Process actual transcripts before pending intimations for cleaner state transitions.
            combined = sorted(nse_items + bse_items, key=lambda c: c.is_pending_transcript)
            for candidate in combined:
                filing_id = self.ingest_candidate(candidate)
                if filing_id is not None:
                    new_filing_ids.append(filing_id)

            time.sleep(random.uniform(0.3, 0.8))
        return new_filing_ids

    def backfill(self, symbol: str, *, lookback_days: int | None = None) -> list[int]:
        """Pull historical concalls for SYMBOL (or ALL) on demand."""
        days = lookback_days or self.cfg.backfill_days
        sym = symbol.strip().upper()
        if sym == "ALL":
            targets = list(WATCHED_COMPANIES)
        else:
            if sym not in COMPANY_BY_SYMBOL:
                raise ValueError(f"Unknown symbol '{sym}'. Configured: {', '.join(COMPANY_BY_SYMBOL)}")
            targets = [COMPANY_BY_SYMBOL[sym]]

        logger.info("Starting backfill for %s (lookback=%d days)...", sym, days)
        return self.poll_companies(targets, lookback_days=days, max_bse_pages=5)

    def replay_cached_filings(self, folder: Path | None = None) -> list[int]:
        """Feed cached PDFs from cache/filings/ through the DB for offline/demo mode."""
        target_dir = folder or self.cfg.cache_dir
        pdf_files = sorted(target_dir.glob("*.pdf"))
        if not pdf_files:
            logger.warning("No cached PDFs found in %s for replay.", target_dir)
            return []

        ready_ids: list[int] = []
        for pdf_path in pdf_files:
            data = pdf_path.read_bytes()
            if not data.startswith(b"%PDF"):
                continue
            digest = hashlib.sha256(data).hexdigest()

            existing = self.db.get_by_sha256(digest)
            if existing:
                if existing["status"] in ("downloaded", "extracted"):
                    ready_ids.append(int(existing["id"]))
                continue

            # Infer company and call date from filename like TCS_2026-10-14_abcd1234.pdf
            stem = pdf_path.stem
            parts = stem.split("_")
            sym = parts[0].upper() if parts else "UNKNOWN"
            company_cfg = COMPANY_BY_SYMBOL.get(sym)
            call_date = parts[1] if len(parts) > 1 and re.match(r"^\d{4}-\d{2}-\d{2}$", parts[1]) else "unknown"
            quarter = infer_quarter(stem, call_date)

            candidate = FilingCandidate(
                source="REPLAY",
                raw_id=f"replay-{digest[:12]}",
                company=company_cfg.name if company_cfg else sym,
                normalized_company=company_cfg.normalized_name if company_cfg else sym.lower(),
                nse_symbol=company_cfg.nse_symbol if company_cfg else sym,
                scrip_code=company_cfg.bse_scrip_code if company_cfg else "000000",
                subject=f"Replay cached transcript ({pdf_path.name})",
                attachment_url=pdf_path.as_uri(),
                is_pdf=True,
                call_date=call_date,
                quarter=quarter,
            )
            filing_id = self.db.upsert_candidate(candidate, status="discovered")
            if self.db.mark_downloaded(filing_id, str(pdf_path), digest):
                ready_ids.append(filing_id)

        return ready_ids
