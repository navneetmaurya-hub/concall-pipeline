"""HTTP plumbing shared by the exchange clients: headers, rate limit, retries."""
from __future__ import annotations

import asyncio
import logging
import random
import time
from typing import Awaitable, Callable, Optional

import httpx

log = logging.getLogger("ingest.http")

BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
}


class RateLimiter:
    """Global minimum gap between requests (shared by all exchange calls)."""

    def __init__(self, min_interval_s: float):
        self.min_interval = min_interval_s
        self._last = 0.0
        self._lock = asyncio.Lock()

    async def wait(self) -> None:
        async with self._lock:
            gap = self.min_interval - (time.monotonic() - self._last)
            if gap > 0:
                await asyncio.sleep(gap + random.uniform(0, 0.4))
            self._last = time.monotonic()


async def request_with_retry(
    do_request: Callable[[], Awaitable[httpx.Response]],
    *,
    limiter: Optional[RateLimiter] = None,
    retries: int = 4,
    on_blocked: Optional[Callable[[], Awaitable[None]]] = None,
    label: str = "request",
) -> httpx.Response:
    """Run a request with rate limiting + exponential backoff.

    - 401/403 -> exchange dropped our session/cookies: call on_blocked() to rebuild it, retry
    - 429/5xx -> back off (honours Retry-After), retry
    - network errors/timeouts -> retry
    """
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        if limiter:
            await limiter.wait()
        try:
            resp = await do_request()
        except (httpx.TransportError, httpx.TimeoutException) as e:
            last_exc = e
            log.warning("%s network error (%s), attempt %d", label, e.__class__.__name__, attempt + 1)
        else:
            if resp.status_code in (401, 403):
                log.warning("%s got %d, refreshing session", label, resp.status_code)
                if on_blocked:
                    await on_blocked()
            elif resp.status_code == 429 or resp.status_code >= 500:
                ra = resp.headers.get("Retry-After")
                if ra and ra.isdigit():
                    await asyncio.sleep(min(int(ra), 60))
                log.warning("%s got %d, backing off", label, resp.status_code)
            else:
                resp.raise_for_status()
                return resp
            last_exc = httpx.HTTPStatusError(f"HTTP {resp.status_code}", request=resp.request, response=resp)
        await asyncio.sleep(min(2 ** attempt, 30) + random.uniform(0, 1))
    assert last_exc is not None
    raise last_exc
