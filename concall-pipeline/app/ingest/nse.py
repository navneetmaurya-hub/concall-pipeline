"""NSE corporate-announcements client.

NSE rejects requests without a warmed-up cookie session and browser-like headers,
so we hit the website first, then call the JSON API with the same client.
NOTE: endpoint/params were taken from the public site; verify in DevTools if NSE changes them.
"""
from __future__ import annotations

import hashlib
import logging
from datetime import datetime, timedelta
from typing import Optional

import httpx

from ..config import Company
from ..models import Announcement
from .http import BROWSER_HEADERS, RateLimiter, request_with_retry

log = logging.getLogger("ingest.nse")

HOME = "https://www.nseindia.com"
WARMUP = f"{HOME}/companies-listing/corporate-filings-announcements"
API = f"{HOME}/api/corporate-announcements"


def _parse_dt(s: str) -> datetime:
    for fmt in ("%Y-%m-%d %H:%M:%S", "%d-%b-%Y %H:%M:%S", "%d-%b-%Y"):
        try:
            return datetime.strptime(s.strip(), fmt)
        except (ValueError, AttributeError):
            continue
    return datetime.now()


class NseClient:
    name = "NSE"

    def __init__(self, limiter: RateLimiter):
        self.limiter = limiter
        self._client: Optional[httpx.AsyncClient] = None
        self._warmed = False

    def _make_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            headers={**BROWSER_HEADERS, "Referer": WARMUP}, timeout=25, follow_redirects=True)

    async def _warm_up(self) -> None:
        if self._client:
            await self._client.aclose()
        self._client = self._make_client()
        await self._client.get(HOME)  # sets the cookies NSE checks for
        await self._client.get(WARMUP)
        self._warmed = True

    async def fetch(self, company: Company, days: int) -> list[Announcement]:
        if not self._warmed:
            await self._warm_up()
        to_d = datetime.now()
        from_d = to_d - timedelta(days=days)
        params = {
            "index": "equities",
            "symbol": company.symbol,
            "from_date": from_d.strftime("%d-%m-%Y"),
            "to_date": to_d.strftime("%d-%m-%Y"),
        }

        async def do():
            return await self._client.get(API, params=params)

        resp = await request_with_retry(do, limiter=self.limiter, on_blocked=self._warm_up,
                                        label=f"NSE {company.symbol}")
        try:
            payload = resp.json()
        except ValueError:
            log.warning("NSE returned non-JSON for %s (likely blocked)", company.symbol)
            self._warmed = False
            return []
        rows = payload if isinstance(payload, list) else payload.get("data", [])
        out: list[Announcement] = []
        for r in rows:
            url = r.get("attchmntFile") or ""
            subject = " | ".join(x for x in (r.get("desc"), r.get("attchmntText")) if x)
            ext = str(r.get("seq_id") or hashlib.sha1((url + subject).encode()).hexdigest()[:12])
            out.append(Announcement(
                source="NSE", ext_id=ext, symbol=r.get("symbol") or company.symbol,
                scrip_code=company.scrip_code, company=r.get("sm_name") or company.name,
                subject=subject, category=r.get("desc") or "",
                published=_parse_dt(r.get("sort_date") or r.get("an_dt") or ""),
                pdf_url=url or None))
        return out

    async def aclose(self) -> None:
        if self._client:
            await self._client.aclose()
