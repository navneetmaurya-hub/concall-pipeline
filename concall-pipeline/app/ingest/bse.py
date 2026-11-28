"""BSE announcements client.

BSE's API needs Origin/Referer headers. Attachments live under
/xml-data/corpfiling/AttachLive/<file>.
NOTE: verify endpoint/params in DevTools if BSE changes them.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Optional

import httpx

from ..config import Company
from ..models import Announcement
from .http import BROWSER_HEADERS, RateLimiter, request_with_retry

log = logging.getLogger("ingest.bse")

API = "https://api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w"
ATTACH = "https://www.bseindia.com/xml-data/corpfiling/AttachLive/{}"
MAX_PAGES = 3


def _parse_dt(s: str) -> datetime:
    try:
        return datetime.fromisoformat((s or "").split(".")[0])
    except ValueError:
        return datetime.now()


class BseClient:
    name = "BSE"

    def __init__(self, limiter: RateLimiter):
        self.limiter = limiter
        self._client: Optional[httpx.AsyncClient] = None

    async def _ensure(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                headers={**BROWSER_HEADERS, "Origin": "https://www.bseindia.com",
                         "Referer": "https://www.bseindia.com/"},
                timeout=25, follow_redirects=True)
        return self._client

    async def _reset(self) -> None:
        if self._client:
            await self._client.aclose()
        self._client = None
        await self._ensure()

    async def fetch(self, company: Company, days: int) -> list[Announcement]:
        if not company.scrip_code:
            return []  # BSE is keyed by scrip code
        client = await self._ensure()
        to_d = datetime.now()
        from_d = to_d - timedelta(days=days)
        out: list[Announcement] = []
        for page in range(1, MAX_PAGES + 1):
            params = {
                "pageno": page, "strCat": "-1", "subcategory": "-1", "strType": "C",
                "strScrip": company.scrip_code, "strSearch": "P",
                "strPrevDate": from_d.strftime("%Y%m%d"), "strToDate": to_d.strftime("%Y%m%d"),
            }

            async def do():
                return await (await self._ensure()).get(API, params=params)

            resp = await request_with_retry(do, limiter=self.limiter, on_blocked=self._reset,
                                            label=f"BSE {company.scrip_code}")
            try:
                rows = resp.json().get("Table") or []
            except ValueError:
                log.warning("BSE returned non-JSON for %s", company.scrip_code)
                break
            if not rows:
                break
            for r in rows:
                att = (r.get("ATTACHMENTNAME") or "").strip()
                subject = " | ".join(x for x in (r.get("NEWSSUB"), r.get("HEADLINE")) if x)
                out.append(Announcement(
                    source="BSE", ext_id=str(r.get("NEWSID") or att), symbol=company.symbol,
                    scrip_code=company.scrip_code, company=r.get("SLONGNAME") or company.name,
                    subject=subject,
                    category=" / ".join(x for x in (r.get("CATEGORYNAME"), r.get("SUBCATNAME")) if x),
                    published=_parse_dt(r.get("NEWS_DT") or r.get("DissemDT") or ""),
                    pdf_url=ATTACH.format(att) if att else None))
            if len(rows) < 50:  # BSE pages are ~50 rows; short page = last page
                break
        return out

    async def aclose(self) -> None:
        if self._client:
            await self._client.aclose()
