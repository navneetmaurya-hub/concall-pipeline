"""NSE corporate-announcements client with session cookie handling."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from config import CompanyConfig
from models import FilingCandidate
from watcher.filters import classify_announcement, infer_quarter, parse_announcement_date
from watcher.resilience import CircuitBreaker, retry_with_backoff

logger = logging.getLogger(__name__)

NSE_HOME_URL = "https://www.nseindia.com"
NSE_REFERER_URL = "https://www.nseindia.com/companies-listing/corporate-filings-announcements"
NSE_API_URL = "https://www.nseindia.com/api/corporate-announcements"

# NSE blocks non-browser User-Agents and requires a Referer matching the filings page.
NSE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": NSE_REFERER_URL,
}


class NSEClient:
    """Polls NSE's JSON announcements endpoint with cookie refresh on 401/403."""

    def __init__(self, timeout: float = 20.0) -> None:
        self.timeout = timeout
        self.breaker = CircuitBreaker(name="NSE")
        self._client = httpx.Client(
            headers=NSE_HEADERS,
            timeout=timeout,
            follow_redirects=True,
        )
        self._cookies_warmed = False

    def close(self) -> None:
        self._client.close()

    def refresh_cookies(self) -> None:
        """Hit NSE pages first so Akamai/NSE sets session cookies before API calls."""
        for url in (NSE_REFERER_URL, NSE_HOME_URL):
            try:
                resp = self._client.get(url)
                if resp.status_code == 200:
                    self._cookies_warmed = True
                    return
            except httpx.HTTPError as exc:
                logger.debug("NSE cookie warmup on %s failed: %s", url, exc)
        # Even when homepage returns 403 to datacenter/bot rules, cookies from headers may be set.
        self._cookies_warmed = True

    def fetch_announcements(
        self,
        company: CompanyConfig,
        *,
        lookback_days: int = 14,
    ) -> list[FilingCandidate]:
        """Fetch and normalize concall-related filings for one company from NSE."""
        if not self.breaker.allow_request():
            logger.debug("NSE circuit breaker open; skipping %s", company.nse_symbol)
            return []

        if not self._cookies_warmed:
            self.refresh_cookies()

        now = datetime.now(timezone.utc)
        start = now - timedelta(days=lookback_days)
        params = {
            "index": "equities",
            "symbol": company.nse_symbol,
            "from_date": start.strftime("%d-%m-%Y"),
            "to_date": now.strftime("%d-%m-%Y"),
        }

        def _do_request() -> list[dict[str, Any]]:
            resp = self._client.get(NSE_API_URL, params=params)
            if resp.status_code in (401, 403):
                logger.info("NSE returned %d for %s; refreshing cookies.", resp.status_code, company.nse_symbol)
                self.refresh_cookies()
                resp = self._client.get(NSE_API_URL, params=params)
            resp.raise_for_status()
            payload = resp.json()
            return payload if isinstance(payload, list) else []

        try:
            rows = retry_with_backoff(_do_request, label=f"NSE:{company.nse_symbol}")
            self.breaker.record_success()
        except Exception as exc:
            self.breaker.record_failure()
            logger.warning("NSE fetch failed for %s: %s", company.nse_symbol, exc)
            return []

        candidates: list[FilingCandidate] = []
        for row in rows:
            subject = str(row.get("attchmntText") or "")
            category = str(row.get("desc") or "")
            pdf_url = row.get("attchmntFile") or None
            has_audio = bool(row.get("voiceUrl"))

            kind = classify_announcement(subject, category, pdf_url, has_audio_link=has_audio)
            if kind == "ignore":
                continue

            announced_at = str(row.get("an_dt") or "")
            call_date = parse_announcement_date(announced_at)
            quarter = infer_quarter(f"{subject} {pdf_url or ''}", call_date)

            candidates.append(
                FilingCandidate(
                    source="NSE",
                    raw_id=str(row.get("seq_id") or row.get("dt") or pdf_url or subject[:40]),
                    company=company.name,
                    normalized_company=company.normalized_name,
                    nse_symbol=company.nse_symbol,
                    scrip_code=company.bse_scrip_code,
                    subject=subject.strip() or category.strip(),
                    category=category.strip(),
                    attachment_url=pdf_url,
                    is_pdf=bool(pdf_url and ".pdf" in pdf_url.lower()),
                    is_pending_transcript=(kind == "pending_transcript"),
                    call_date=call_date,
                    quarter=quarter,
                    announced_at=announced_at,
                )
            )
        return candidates
