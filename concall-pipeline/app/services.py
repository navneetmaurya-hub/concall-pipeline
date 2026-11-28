"""Wires the stages together (used by the web app and the CLI)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .config import Settings
from .db import Database
from .ingest.bse import BseClient
from .ingest.downloader import Downloader
from .ingest.http import RateLimiter
from .ingest.nse import NseClient
from .ingest.watcher import Watcher
from .pipeline import Pipeline
from .serve.ws import Hub
from .summarize import LLMProvider, build_provider


@dataclass
class Services:
    settings: Settings
    db: Database
    hub: Hub
    provider: LLMProvider
    pipeline: Pipeline
    watcher: Optional[Watcher]
    clients: list
    downloader: Downloader

    async def aclose(self) -> None:
        for c in self.clients:
            await c.aclose()
        await self.downloader.aclose()


def build_services(settings: Settings, provider: LLMProvider | None = None) -> Services:
    db = Database(settings.db_path)
    hub = Hub()
    limiter = RateLimiter(settings.min_request_interval_s)  # ONE limiter shared across exchanges
    downloader = Downloader(settings.pdf_dir, limiter)
    provider = provider or build_provider(settings)
    pipeline = Pipeline(settings, db, hub, provider, downloader)
    clients = []
    if settings.nse_enabled:
        clients.append(NseClient(limiter))
    if settings.bse_enabled:
        clients.append(BseClient(limiter))
    watcher = Watcher(settings, db, clients, pipeline.enqueue)
    return Services(settings, db, hub, provider, pipeline, watcher, clients, downloader)
