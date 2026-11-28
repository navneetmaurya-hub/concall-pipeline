"""FastAPI app: starts the watcher + worker as background tasks alongside the API/WebSocket/UI."""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from .config import get_settings
from .serve.api import STATIC, router
from .services import build_services

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
log = logging.getLogger("main")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    svc = build_services(settings)
    app.state.svc = svc
    tasks = [asyncio.create_task(svc.pipeline.run_worker(), name="worker")]
    n = await svc.pipeline.requeue_unfinished()
    if n:
        log.info("re-queued %d unfinished filing(s) from a previous run", n)
    if settings.watcher_enabled:
        tasks.append(asyncio.create_task(svc.watcher.run(), name="watcher"))
    else:
        log.warning("WATCHER_ENABLED=false: not polling exchanges")
    log.info("up. LLM=%s:%s  UI -> http://localhost:8000", svc.provider.name, svc.provider.model)
    try:
        yield
    finally:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await svc.aclose()


app = FastAPI(title="Concall Pipeline", lifespan=lifespan)
app.include_router(router)
app.mount("/static", StaticFiles(directory=STATIC), name="static")
