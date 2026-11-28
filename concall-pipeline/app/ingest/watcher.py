"""The real-time part: poll NSE + BSE forever, classify, de-dupe, enqueue."""
from __future__ import annotations

import asyncio
import logging
import random
from typing import Awaitable, Callable

from ..config import Company, Settings
from ..db import Database
from ..models import Announcement
from .classifier import classify

log = logging.getLogger("ingest.watcher")


class Watcher:
    def __init__(self, settings: Settings, db: Database, clients: list,
                 enqueue: Callable[[str], Awaitable[None]]):
        self.settings = settings
        self.db = db
        self.clients = clients
        self.enqueue = enqueue
        self._first = True

    async def _handle(self, ann: Announcement) -> int:
        kind = classify(ann)
        if not kind:
            return 0
        ann.kind = kind
        fid, status = self.db.register(ann)
        if fid is None:
            return 0
        log.info("[%s] %s %s -> %s (%s)", ann.source, ann.symbol, kind, status, ann.subject[:70])
        if status == "queued":
            await self.enqueue(fid)
            return 1
        return 0

    async def scan(self, companies: list[Company], days: int) -> int:
        """One pass over all clients x companies. A failure in one never stops the rest."""
        new = 0
        for client in self.clients:
            for company in companies:
                try:
                    anns = await client.fetch(company, days)
                except Exception as e:  # noqa: BLE001 - keep the loop alive no matter what
                    log.warning("%s fetch failed for %s: %s", client.name, company.symbol, e)
                    continue
                for ann in anns:
                    new += await self._handle(ann)
        return new

    async def backfill(self, symbol: str, days: int, scrip_code: str = "") -> int:
        """Bonus: pull historical concalls for one company on demand."""
        company = self.settings.company_by_symbol(symbol) or Company(
            symbol=symbol.upper(), name=symbol.upper(), scrip_code=scrip_code)
        return await self.scan([company], days)

    async def run(self) -> None:
        log.info("watcher started: %d companies, poll every ~%ss", len(self.settings.companies),
                 self.settings.poll_interval_s)
        while True:
            days = self.settings.lookback_days_initial if self._first else self.settings.lookback_days_poll
            try:
                n = await self.scan(self.settings.companies, days)
                log.info("poll complete (%d day window): %d new transcript(s)", days, n)
                self._first = False
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("poll crashed; continuing")
            jitter = random.uniform(-self.settings.poll_jitter_s, self.settings.poll_jitter_s)
            await asyncio.sleep(max(15, self.settings.poll_interval_s + jitter))
