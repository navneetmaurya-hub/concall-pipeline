"""Optional XBRL metadata parser and cover-page date/quarter extractor."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from typing import Optional


def parse_xbrl_metadata(xbrl_path_or_xml: str | Path) -> dict[str, str]:
    """Parse company, scrip code, event date, and quarter from an XBRL/XML filing if available."""
    if isinstance(xbrl_path_or_xml, Path) or not str(xbrl_path_or_xml).lstrip().startswith("<"):
        path = Path(xbrl_path_or_xml)
        if not path.exists():
            return {}
        xml_text = path.read_text(encoding="utf-8", errors="replace")
    else:
        xml_text = str(xbrl_path_or_xml)

    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return {}

    wanted = {
        "company": ("NameOfTheCompany", "CompanyName", "EntityName"),
        "scrip_code": ("ScripCode", "BSEScripCode", "SecurityCode"),
        "nse_symbol": ("Symbol", "NSESymbol"),
        "event_date": ("DateOfMeeting", "DateOfEvent", "EventDate", "DateOfStartOfMeeting"),
        "quarter": ("Quarter", "PeriodOfReport", "ReportingQuarter"),
    }

    found: dict[str, str] = {}
    for elem in root.iter():
        local_tag = elem.tag.split("}")[-1]
        text = (elem.text or "").strip()
        if not text:
            continue
        for out_key, candidates in wanted.items():
            if out_key not in found and local_tag in candidates:
                found[out_key] = text
    return found


def extract_cover_metadata(text: str) -> dict[str, Optional[str]]:
    """Extract explicit call date and quarter from the first ~2 pages of transcript text."""
    head = text[:3500]
    quarter = None
    q_match = re.search(r"\b(Q[1-4])\s*[-_]?\s*FY\s*'?(\d{2,4})\b", head, re.IGNORECASE)
    if q_match:
        yr = q_match.group(2)
        quarter = f"{q_match.group(1).upper()}FY{yr[-2:] if len(yr) == 4 else yr}"

    call_date = None
    # Match patterns like 'October 30, 2026' or '27th October 2026'
    date_match = re.search(
        r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{4})\b",
        head,
        re.IGNORECASE,
    )
    if date_match:
        raw = f"{date_match.group(1)} {date_match.group(2)} {date_match.group(3)}"
        try:
            call_date = datetime.strptime(raw, "%d %B %Y").strftime("%Y-%m-%d")
        except ValueError:
            pass
    else:
        date_match2 = re.search(
            r"\b(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2}),?\s+(\d{4})\b",
            head,
            re.IGNORECASE,
        )
        if date_match2:
            raw = f"{date_match2.group(2)} {date_match2.group(1)} {date_match2.group(3)}"
            try:
                call_date = datetime.strptime(raw, "%d %B %Y").strftime("%Y-%m-%d")
            except ValueError:
                pass

    return {"quarter": quarter, "call_date": call_date}
