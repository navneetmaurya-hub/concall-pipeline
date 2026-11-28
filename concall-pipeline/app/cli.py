"""Utility commands (run from the repo root):

  python -m app.cli backfill --symbol TCS --days 120      # pull + summarise historical concalls
  python -m app.cli process-file x.pdf --symbol TCS --company "Tata Consultancy Services"
  python -m app.cli export-samples --n 3                  # dump raw/json/md into samples/
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import shutil
from datetime import datetime
from pathlib import Path

from .config import ROOT, get_settings
from .models import Announcement
from .services import build_services

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")


async def _backfill(a) -> None:
    svc = build_services(get_settings())
    try:
        n = await svc.watcher.backfill(a.symbol, a.days, a.scrip_code)
        print(f"queued {n} transcript(s); processing...")
        await svc.pipeline.process_queued()
    finally:
        await svc.aclose()


async def _process_file(a) -> None:
    svc = build_services(get_settings())
    try:
        pdf = Path(a.pdf).resolve()
        sha = hashlib.sha256(pdf.read_bytes()).hexdigest()
        ann = Announcement(source="MANUAL", ext_id=sha[:16], symbol=a.symbol.upper(), scrip_code=a.scrip_code,
                           company=a.company or a.symbol.upper(), subject=f"Transcript {pdf.name}",
                           category="manual", published=datetime.fromisoformat(a.date) if a.date else datetime.now(),
                           pdf_url=str(pdf), kind="transcript")
        fid = svc.db.add_manual(ann, str(pdf))
        await svc.pipeline.enqueue(fid)
        await svc.pipeline.process_queued()
        print(json.dumps(svc.db.get_filing(fid), indent=2, default=str)[:600])
    finally:
        await svc.aclose()


def _export(a) -> None:
    s = get_settings()
    svc = build_services(s)
    out_root = Path(a.out or ROOT / "samples")
    seen, count = set(), 0
    for r in svc.db.list_summaries(limit=500):
        if r["symbol"] in seen:
            continue
        f = svc.db.get_filing(r["filing_id"]) or {}
        d = out_root / f"{r['symbol']}_{r['quarter'].replace(' ', '')}"
        d.mkdir(parents=True, exist_ok=True)
        if f.get("text_path") and Path(f["text_path"]).exists():
            shutil.copy(f["text_path"], d / "transcript.txt")
        (d / "summary.json").write_text(json.dumps(r["data"], indent=2, ensure_ascii=False))
        (d / "summary.md").write_text(r["markdown"], encoding="utf-8")
        seen.add(r["symbol"])
        count += 1
        print("exported", d)
        if count >= a.n:
            break
    if count < a.n:
        print(f"only {count} summaries available so far")


def main() -> None:
    p = argparse.ArgumentParser(prog="app.cli")
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("backfill")
    b.add_argument("--symbol", required=True)
    b.add_argument("--days", type=int, default=120)
    b.add_argument("--scrip-code", default="")
    f = sub.add_parser("process-file")
    f.add_argument("pdf")
    f.add_argument("--symbol", required=True)
    f.add_argument("--company", default="")
    f.add_argument("--scrip-code", default="")
    f.add_argument("--date", default="", help="filing date YYYY-MM-DD (default: today)")
    e = sub.add_parser("export-samples")
    e.add_argument("--n", type=int, default=3)
    e.add_argument("--out", default="")
    a = p.parse_args()
    if a.cmd == "backfill":
        asyncio.run(_backfill(a))
    elif a.cmd == "process-file":
        asyncio.run(_process_file(a))
    else:
        _export(a)


if __name__ == "__main__":
    main()
