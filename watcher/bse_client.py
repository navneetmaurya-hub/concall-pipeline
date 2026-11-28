"""BSE corporate-announcements client using BseIndiaAPI."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import httpx

from config import CompanyConfig
from models import FilingCandidate
from watcher.filters import classify_announcement, infer_quarter, parse_announcement_date
from watcher.resilience import CircuitBreaker, retry_with_backoff

logger = logging.getLogger(__name__)

BSE_API_URL = "https://api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w"
BSE_ATTACH_LIVE = "https://www.bseindia.com/xml-data/corpfiling/AttachLive/"
BSE_ATTACH_HIS = "https://www.bseindia.com/xml-data/corpfiling/AttachHis/"

# BSE API rejects requests missing Referer/Origin of bseindia.com.
BSE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://www.bseindia.com/",
    "Origin": "https://www.bseindia.com",
}


def build_bse_pdf_url(attachment_name: Optional[str], pdf_flag: Any) -> Optional[str]:
    """BSE moves older PDFs from AttachLive/ to AttachHis/ when PDFFLAG == 1."""
    if not attachment_name:
        return None
    name = str(attachment_name).strip()
    if not name:
        return None
    base = BSE_ATTACH_HIS if str(pdf_flag).strip() == "1" else BSE_ATTACH_LIVE
    return f"{base}{name}"


class BSEClient:
    """Polls BSE BseIndiaAPI announcements endpoint for a given scrip code."""

    def __init__(self, timeout: float = 20.0) -> None:
        self.timeout = timeout
        self.breaker = CircuitBreaker(name="BSE")
        self._client = httpx.Client(
            headers=BSE_HEADERS,
            timeout=timeout,
            follow_redirects=True,
        )

    def close(self) -> None:
        self._client.close()

    def fetch_announcements(
        self,
        company: CompanyConfig,
        *,
        lookback_days: int = 14,
        max_pages: int = 3,
    ) -> list[FilingCandidate]:
        """Fetch and normalize concall-related filings for one company from BSE."""
        if not self.breaker.allow_request():
            logger.debug("BSE circuit breaker open; skipping %s", company.nse_symbol)
            return []

        now = datetime.now(timezone.utc)
        start = now - timedelta(days=lookback_days)
        all_rows: list[dict[str, Any]] = []

        try:
            for page in range(1, max_pages + 1):
                params = {
                    "pageno": page,
                    "strCat": "-1",
                    "strPrevDate": start.strftime("%Y%m%d"),
                    "strScrip": company.bse_scrip_code,
                    "strSearch": "P",
                    "strToDate": now.strftime("%Y%m%d"),
                    "strType": "C",
                    "subcategory": "-1",
                }

                def _do_request() -> list[dict[str, Any]]:
                    resp = self._client.get(BSE_API_URL, params=params)
                    resp.raise_for_status()
                    data = resp.json()
                    return data.get("Table", []) if isinstance(data, dict) else []

                rows = retry_with_backoff(_do_request, label=f"BSE:{company.bse_scrip_code}:p{page}")
                if not rows:
                    break
                all_rows.extend(rows)
                if len(rows) < 25:
                    break
            self.breaker.record_success()
        except Exception as exc:
            self.breaker.record_failure()
            logger.warning("BSE fetch failed for %s (%s): %s", company.nse_symbol, company.bse_scrip_code, exc)
            return []

        candidates: list[FilingCandidate] = []
        for row in all_rows:
            subcat = str(row.get("SUBCATNAME") or "")
            newssub = str(row.get("NEWSSUB") or "")
            headline = str(row.get("HEADLINE") or "")
            more = str(row.get("MORE") or "")
            subject = " | ".join(part for part in (newssub, headline, more) if part and part != "Enclosed")
            pdf_url = build_bse_pdf_url(row.get("ATTACHMENTNAME"), row.get("PDFFLAG"))
            has_audio = bool(row.get("AUDIO_VIDEO_FILE"))

            kind = classify_announcement(subject, subcat, pdf_url, has_audio_link=has_audio)
            if kind == "ignore":
                continue

            announced_at = str(row.get("DT_TM") or row.get("NEWS_DT") or "")
            call_date = parse_announcement_date(announced_at)
            quarter = infer_quarter(f"{subcat} {subject}", call_date)

            candidates.append(
                FilingCandidate(
                    source="BSE",
                    raw_id=str(row.get("NEWSID") or row.get("BSENewsid") or pdf_url or subject[:40]),
                    company=company.name,
                    normalized_company=company.normalized_name,
                    nse_symbol=company.nse_symbol,
                    scrip_code=company.bse_scrip_code,
                    subject=subject.strip() or subcat.strip(),
                    category=subcat.strip(),
                    attachment_url=pdf_url,
                    is_pdf=bool(pdf_url and ".pdf" in pdf_url.lower()),
                    is_pending_transcript=(kind == "pending_transcript"),
                    call_date=call_date,
                    quarter=quarter,
                    announced_at=announced_at,
                )
            )
        return candidates
