"""REST + WebSocket endpoints and the static UI."""
from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel

router = APIRouter()
STATIC = Path(__file__).parent / "static"


def _state(obj):
    return obj.app.state.svc


@router.get("/api/health")
async def health(request: Request):
    svc = _state(request)
    return {"ok": True, "ws_clients": len(svc.hub.clients), "queue": svc.pipeline.queue.qsize(),
            "llm": f"{svc.provider.name}:{svc.provider.model}", "watcher": svc.settings.watcher_enabled}


@router.get("/api/companies")
async def companies(request: Request):
    svc = _state(request)
    have = {c["symbol"]: c for c in svc.db.companies()}
    out = []
    for c in svc.settings.companies:
        row = have.get(c.symbol, {})
        out.append({"symbol": c.symbol, "name": c.name, "sector": c.sector,
                    "summaries": row.get("summaries", 0), "latest_quarter": row.get("latest_quarter"),
                    "latest_call_date": row.get("latest_call_date")})
    known = {c.symbol for c in svc.settings.companies}
    out += [{"symbol": s, "name": s, "sector": "", **{k: v for k, v in r.items() if k != "symbol"}}
            for s, r in have.items() if s not in known]  # e.g. ad-hoc backfills
    return out


@router.get("/api/summaries")
async def summaries(request: Request, symbol: str | None = None, limit: int = 20):
    return [r["data"] for r in _state(request).db.list_summaries(symbol, min(limit, 100))]


@router.get("/api/summaries/{filing_id}")
async def summary(request: Request, filing_id: str):
    r = _state(request).db.get_summary(filing_id)
    if not r:
        raise HTTPException(404, "summary not found")
    return r["data"]


@router.get("/api/summaries/{filing_id}/markdown", response_class=PlainTextResponse)
async def summary_md(request: Request, filing_id: str):
    r = _state(request).db.get_summary(filing_id)
    if not r:
        raise HTTPException(404, "summary not found")
    return r["markdown"]


@router.get("/api/filings")
async def filings(request: Request, limit: int = 100):
    keep = ("id", "source", "symbol", "company", "subject", "kind", "published", "status", "error",
            "attempts", "quarter", "duplicate_of")
    return [{k: r.get(k) for k in keep} for r in _state(request).db.list_filings(min(limit, 500))]


class BackfillRequest(BaseModel):
    symbol: str
    days: int = 365
    scrip_code: str = ""


@router.post("/api/backfill", status_code=202)
async def backfill(request: Request, body: BackfillRequest):
    svc = _state(request)
    if svc.watcher is None:
        raise HTTPException(503, "watcher not available")
    asyncio.create_task(svc.watcher.backfill(body.symbol, min(body.days, 1500), body.scrip_code))
    return {"accepted": True, "symbol": body.symbol.upper(), "days": body.days}


@router.websocket("/ws/summaries")
async def ws_summaries(ws: WebSocket, replay: int = 0):
    """Subscribe to live messages. Messages: {"type":"summary","data":{...}} and
    {"type":"status",...}. Use ?replay=N to receive the last N summaries on connect."""
    svc = ws.app.state.svc
    await svc.hub.connect(ws)
    try:
        await ws.send_json({"type": "hello", "data": {"message": "subscribed", "replay": replay}})
        for r in reversed(svc.db.list_summaries(limit=min(replay, 50))):
            await ws.send_json({"type": "summary", "data": r["data"], "replayed": True})
        while True:
            await ws.receive_text()  # we ignore client messages; this detects disconnects
    except WebSocketDisconnect:
        pass
    finally:
        svc.hub.disconnect(ws)


@router.get("/")
async def index():
    return FileResponse(STATIC / "index.html")
