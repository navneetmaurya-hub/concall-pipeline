"""Infer fiscal quarter and call date from the text (fallback: filing date)."""
from __future__ import annotations

import re
from datetime import datetime, timedelta

MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august", "september",
     "october", "november", "december"], 1)}
# Indian FY: Apr-Jun Q1, Jul-Sep Q2, Oct-Dec Q3, Jan-Mar Q4 ; FY label = year in which March falls
QUARTER_END_MONTH = {6: 1, 9: 2, 12: 3, 3: 4}


def _fy_label(q: int, fy_end_year: int) -> str:
    return f"Q{q} FY{str(fy_end_year)[-2:]}"


def quarter_from_text(text: str) -> str | None:
    head = text[:4000]
    m = re.search(r"\bQ([1-4])\s*[-' ]?\s*(?:FY)?\s*['’-]?\s*(\d{2,4})\b", head, re.I)
    if m:
        y = int(m.group(2))
        return _fy_label(int(m.group(1)), y if y > 100 else 2000 + y)
    m = re.search(r"\b([1-4])Q\s*(?:FY)?\s*['’-]?\s*(\d{2,4})\b", head, re.I)
    if m:
        y = int(m.group(2))
        return _fy_label(int(m.group(1)), y if y > 100 else 2000 + y)
    m = re.search(r"quarter\s+ended\s+(?:on\s+)?(?:\d{1,2}(?:st|nd|rd|th)?\s+)?([A-Za-z]+)\s*\d{0,2},?\s*(\d{4})", head, re.I)
    if m and m.group(1).lower() in MONTHS:
        month, year = MONTHS[m.group(1).lower()], int(m.group(2))
        if month in QUARTER_END_MONTH:
            return _fy_label(QUARTER_END_MONTH[month], year + (1 if month != 3 else 0))
    return None


def quarter_from_filing_date(d: datetime) -> str:
    """Calls happen ~2-6 weeks after quarter end, so filing month tells us the quarter."""
    m = d.month
    q = {7: 1, 8: 1, 9: 1, 10: 2, 11: 2, 12: 2, 1: 3, 2: 3, 3: 3, 4: 4, 5: 4, 6: 4}[m]
    fy_end = d.year + 1 if q in (1, 2) else d.year
    return _fy_label(q, fy_end)


def call_date_from_text(text: str, published: datetime) -> str:
    head = text[:2500]
    pat = re.compile(
        r"(\d{1,2})(?:st|nd|rd|th)?[\s,]+(" + "|".join(m[:3] for m in MONTHS) + r")[a-z]*[\s,]+(\d{4})", re.I)
    for m in pat.finditer(head):
        mon = [v for k, v in MONTHS.items() if k.startswith(m.group(2).lower())][0]
        try:
            d = datetime(int(m.group(3)), mon, int(m.group(1)))
        except ValueError:
            continue
        if published - timedelta(days=45) <= d <= published + timedelta(days=1):
            return d.date().isoformat()
    return published.date().isoformat()
