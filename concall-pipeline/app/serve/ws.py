"""WebSocket hub: fan out every new summary to all connected subscribers."""
from __future__ import annotations

import asyncio
import json
import logging

from fastapi import WebSocket

log = logging.getLogger("serve.ws")


class Hub:
    def __init__(self) -> None:
        self.clients: set[WebSocket] = set()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self.clients.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self.clients.discard(ws)

    async def broadcast(self, message: dict) -> None:
        if not self.clients:
            return
        payload = json.dumps(message, ensure_ascii=False)

        async def send(ws: WebSocket):
            try:
                await asyncio.wait_for(ws.send_text(payload), timeout=5)
            except Exception:  # noqa: BLE001 - dead/slow client: drop it
                self.disconnect(ws)

        await asyncio.gather(*(send(ws) for ws in list(self.clients)))
