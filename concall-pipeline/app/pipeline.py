"""Worker that moves a filing through: download -> extract -> summarize -> save -> broadcast."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from pathlib import Path

from .config import Settings
from .db import Database
from .extract import ExtractionError, extract_document
from .ingest.downloader import Downloader, DownloadError
from .serve.ws import Hub
from .summarize import LLMError, LLMProvider, render_markdown, summarize

log = logging.getLogger("pipeline")

IN_PROGRESS = ("queued", "downloading", "extracting", "summarizing")


class Pipeline:
    def __init__(self, settings: Settings, db: Database, hub: Hub, provider: LLMProvider,
                 downloader: Downloader):
        self.s, self.db, self.hub, self.provider, self.downloader = settings, db, hub, provider, downloader
        self.queue: asyncio.Queue[str] = asyncio.Queue()

    async def enqueue(self, filing_id: str) -> None:
        await self.queue.put(filing_id)

    async def requeue_unfinished(self) -> int:
        """After a restart, pick up anything that was mid-flight (or failed but retryable)."""
        rows = self.db.by_status(*IN_PROGRESS) + [
            r for r in self.db.by_status("failed") if r["attempts"] < self.s.max_attempts]
        for r in rows:
            await self.enqueue(r["id"])
        return len(rows)

    async def run_worker(self) -> None:
        while True:
            fid = await self.queue.get()
            try:
                await self.process(fid)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - never let the worker die
                log.exception("unhandled error processing %s", fid)
            finally:
                self.queue.task_done()

    async def process_queued(self) -> None:
        """Process everything currently queued, then return (used by the CLI)."""
        while not self.queue.empty():
            await self.process(await self.queue.get())

    # ------------------------------------------------------------------
    async def _status(self, fid: str, status: str, error: str | None = None) -> None:
        self.db.set_status(fid, status, error)
        f = self.db.get_filing(fid) or {}
        await self.hub.broadcast({"type": "status", "data": {
            "filing_id": fid, "symbol": f.get("symbol"), "status": status, "error": error}})

    async def process(self, fid: str) -> None:
        f = self.db.get_filing(fid)
        if not f or f["status"] in ("done", "duplicate", "superseded"):
            return
        attempts = self.db.bump_attempts(fid)
        log.info("processing %s %s (%s) attempt %d", f["symbol"], f["source"], fid, attempts)
        try:
            # ---- 1. download (or use local file for manual runs)
            await self._status(fid, "downloading")
            if f.get("pdf_path") and Path(f["pdf_path"]).exists():
                pdf, sha = Path(f["pdf_path"]), __import__("hashlib").sha256(Path(f["pdf_path"]).read_bytes()).hexdigest()
            else:
                pdf, sha = await self.downloader.fetch(f["pdf_url"], f["source"])
            self.db.update_filing(fid, pdf_path=str(pdf), pdf_sha256=sha)

            twin = self.db.find_done_by_sha(sha, fid)  # same PDF filed on NSE and BSE
            if twin:
                self.db.update_filing(fid, duplicate_of=twin["id"])
                await self._status(fid, "duplicate")
                return

            # ---- 2. extract
            await self._status(fid, "extracting")
            published = datetime.fromisoformat(f["published"])
            ex = await asyncio.to_thread(extract_document, pdf, published, f["subject"] or "")
            text_path = self.s.text_dir / f"{fid}.txt"
            text_path.write_text(ex.text, encoding="utf-8")
            self.db.update_filing(fid, text_path=str(text_path), quarter=ex.quarter, call_date=ex.call_date)

            # ---- 3. summarize
            await self._status(fid, "summarizing")
            meta = {"company": f["company"], "symbol": f["symbol"], "scrip_code": f["scrip_code"] or "",
                    "source": f["source"], "source_url": f["pdf_url"] or "", "filing_id": fid,
                    "sha": sha, "quarter": ex.quarter}
            summary = await summarize(self.provider, ex, meta, self.s.chunk_chars)
            md = render_markdown(summary)
            data = summary.model_dump()
            self.db.save_summary(fid, f["symbol"], summary.quarter, summary.call_date, data, md)

            # ---- 4. announce
            await self._status(fid, "done")
            await self.hub.broadcast({"type": "summary", "data": data})
            log.info("DONE %s %s (%d warnings)", f["symbol"], summary.quarter, len(summary.warnings))

        except (DownloadError, ExtractionError, LLMError, OSError, ValueError) as e:
            await self._fail(fid, attempts, f"{e.__class__.__name__}: {e}")
        except Exception as e:  # noqa: BLE001
            log.exception("unexpected failure for %s", fid)
            await self._fail(fid, attempts, f"{e.__class__.__name__}: {e}")

    async def _fail(self, fid: str, attempts: int, msg: str) -> None:
        log.warning("filing %s failed (attempt %d/%d): %s", fid, attempts, self.s.max_attempts, msg)
        await self._status(fid, "failed", msg)
        if attempts < self.s.max_attempts:  # retry later with backoff
            delay = 60 * attempts
            asyncio.get_running_loop().call_later(
                delay, lambda: asyncio.ensure_future(self.enqueue(fid)))
