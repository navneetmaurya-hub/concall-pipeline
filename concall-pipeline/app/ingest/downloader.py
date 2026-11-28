"""Download transcript PDFs with retries + on-disk cache (keyed by URL)."""
from __future__ import annotations

import hashlib
import logging
from pathlib import Path

import httpx

from .http import BROWSER_HEADERS, RateLimiter, request_with_retry

log = logging.getLogger("ingest.download")


class DownloadError(RuntimeError):
    pass


class Downloader:
    def __init__(self, pdf_dir: Path, limiter: RateLimiter):
        self.pdf_dir = pdf_dir
        self.limiter = limiter
        self._client = httpx.AsyncClient(headers=BROWSER_HEADERS, timeout=60, follow_redirects=True)

    async def fetch(self, url: str, source: str) -> tuple[Path, str]:
        """Returns (path, sha256). Re-uses the cached file if present (bonus: caching)."""
        key = hashlib.sha1(url.encode()).hexdigest()[:16]
        path = self.pdf_dir / f"{key}.pdf"
        if path.exists() and path.stat().st_size > 1000:
            return path, hashlib.sha256(path.read_bytes()).hexdigest()

        referer = "https://www.nseindia.com/" if source == "NSE" else "https://www.bseindia.com/"

        async def do():
            return await self._client.get(url, headers={"Referer": referer})

        resp = await request_with_retry(do, limiter=self.limiter, label=f"download {url[-40:]}")
        data = resp.content
        if not data.startswith(b"%PDF"):
            raise DownloadError(f"not a PDF (got {len(data)} bytes, starts {data[:20]!r})")
        path.write_bytes(data)
        return path, hashlib.sha256(data).hexdigest()

    async def aclose(self) -> None:
        await self._client.aclose()
