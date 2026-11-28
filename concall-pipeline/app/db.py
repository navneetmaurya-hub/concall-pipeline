"""SQLite persistence: filings (with status machine) and summaries."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from .models import Announcement

SCHEMA = """
CREATE TABLE IF NOT EXISTS filings (
    id TEXT PRIMARY KEY,
    source TEXT, ext_id TEXT, symbol TEXT, scrip_code TEXT, company TEXT,
    subject TEXT, category TEXT, kind TEXT,
    published TEXT, pdf_url TEXT, pdf_path TEXT, pdf_sha256 TEXT, text_path TEXT,
    quarter TEXT, call_date TEXT,
    status TEXT, error TEXT, attempts INTEGER DEFAULT 0, duplicate_of TEXT,
    created_at TEXT, updated_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_filings_symbol ON filings(symbol);
CREATE INDEX IF NOT EXISTS idx_filings_status ON filings(status);
CREATE INDEX IF NOT EXISTS idx_filings_sha ON filings(pdf_sha256);
CREATE TABLE IF NOT EXISTS summaries (
    filing_id TEXT PRIMARY KEY,
    symbol TEXT, quarter TEXT, call_date TEXT,
    json TEXT, markdown TEXT, created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_summaries_symbol ON summaries(symbol);
"""

DUP_WINDOW = timedelta(days=3)  # same company, same kind, within 3 days => same filing
AUDIO_WINDOW = timedelta(days=21)  # a transcript supersedes an audio-only entry this recent


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def make_filing_id(source: str, ext_id: str) -> str:
    return hashlib.sha1(f"{source}:{ext_id}".encode()).hexdigest()[:16]


class Database:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    # ------------------------------------------------------------ helpers
    def _exec(self, sql: str, args: tuple = ()):
        with self._lock:
            cur = self._conn.execute(sql, args)
            self._conn.commit()
            return cur

    def _all(self, sql: str, args: tuple = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql, args).fetchall()]

    def _one(self, sql: str, args: tuple = ()) -> Optional[dict]:
        rows = self._all(sql, args)
        return rows[0] if rows else None

    # ------------------------------------------------------------ filings
    def register(self, ann: Announcement) -> tuple[Optional[str], str]:
        """Insert an announcement. Returns (filing_id, status) or (None, 'exists')
        if this exact exchange record was already seen.

        De-duplication layers:
          1. exact (source, ext_id) already stored          -> ignored
          2. same symbol + kind within DUP_WINDOW (NSE vs BSE) -> stored as 'duplicate'
          3. (later, in the pipeline) identical PDF sha256     -> marked 'duplicate'
        """
        fid = make_filing_id(ann.source, ann.ext_id)
        if self._one("SELECT id FROM filings WHERE id=?", (fid,)):
            return None, "exists"

        dup_of = None
        for r in self._all(
            "SELECT id, published, status FROM filings WHERE symbol=? AND kind=? "
            "AND status NOT IN ('duplicate','superseded')",
            (ann.symbol, ann.kind),
        ):
            try:
                if abs(datetime.fromisoformat(r["published"]) - ann.published) <= DUP_WINDOW:
                    dup_of = r["id"]
                    break
            except ValueError:
                continue

        status = "duplicate" if dup_of else ("queued" if ann.kind == "transcript" else "awaiting_transcript")
        ts = now_iso()
        self._exec(
            "INSERT INTO filings (id, source, ext_id, symbol, scrip_code, company, subject, category, kind,"
            " published, pdf_url, status, duplicate_of, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (fid, ann.source, ann.ext_id, ann.symbol, ann.scrip_code, ann.company, ann.subject,
             ann.category, ann.kind, ann.published.isoformat(), ann.pdf_url, status, dup_of, ts, ts),
        )
        if ann.kind == "transcript" and not dup_of:
            self._supersede_audio(ann.symbol, ann.published)
        return fid, status

    def _supersede_audio(self, symbol: str, published: datetime) -> None:
        for r in self._all(
            "SELECT id, published FROM filings WHERE symbol=? AND kind='audio' AND status='awaiting_transcript'",
            (symbol,),
        ):
            try:
                if timedelta(0) <= published - datetime.fromisoformat(r["published"]) <= AUDIO_WINDOW:
                    self.set_status(r["id"], "superseded")
            except ValueError:
                continue

    def add_manual(self, ann: Announcement, pdf_path: str) -> str:
        fid = make_filing_id(ann.source, ann.ext_id)
        ts = now_iso()
        self._exec(
            "INSERT OR REPLACE INTO filings (id, source, ext_id, symbol, scrip_code, company, subject,"
            " category, kind, published, pdf_url, pdf_path, status, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (fid, ann.source, ann.ext_id, ann.symbol, ann.scrip_code, ann.company, ann.subject,
             ann.category, "transcript", ann.published.isoformat(), ann.pdf_url, pdf_path, "queued", ts, ts),
        )
        return fid

    def get_filing(self, fid: str) -> Optional[dict]:
        return self._one("SELECT * FROM filings WHERE id=?", (fid,))

    def update_filing(self, fid: str, **fields) -> None:
        if not fields:
            return
        fields["updated_at"] = now_iso()
        cols = ", ".join(f"{k}=?" for k in fields)
        self._exec(f"UPDATE filings SET {cols} WHERE id=?", (*fields.values(), fid))

    def set_status(self, fid: str, status: str, error: str | None = None) -> None:
        self.update_filing(fid, status=status, error=error)

    def bump_attempts(self, fid: str) -> int:
        self._exec("UPDATE filings SET attempts = attempts + 1 WHERE id=?", (fid,))
        return int(self.get_filing(fid)["attempts"])

    def by_status(self, *statuses: str) -> list[dict]:
        q = ",".join("?" * len(statuses))
        return self._all(f"SELECT * FROM filings WHERE status IN ({q}) ORDER BY published", tuple(statuses))

    def find_done_by_sha(self, sha: str, exclude_id: str) -> Optional[dict]:
        return self._one(
            "SELECT * FROM filings WHERE pdf_sha256=? AND id!=? AND status NOT IN ('failed','duplicate','superseded')",
            (sha, exclude_id),
        )

    def list_filings(self, limit: int = 200) -> list[dict]:
        return self._all("SELECT * FROM filings ORDER BY published DESC LIMIT ?", (limit,))

    # ---------------------------------------------------------- summaries
    def save_summary(self, filing_id: str, symbol: str, quarter: str, call_date: str,
                     data: dict, markdown: str) -> None:
        self._exec(
            "INSERT OR REPLACE INTO summaries (filing_id, symbol, quarter, call_date, json, markdown, created_at)"
            " VALUES (?,?,?,?,?,?,?)",
            (filing_id, symbol, quarter, call_date, json.dumps(data, ensure_ascii=False), markdown, now_iso()),
        )

    def get_summary(self, filing_id: str) -> Optional[dict]:
        r = self._one("SELECT * FROM summaries WHERE filing_id=?", (filing_id,))
        if r:
            r["data"] = json.loads(r.pop("json"))
        return r

    def list_summaries(self, symbol: str | None = None, limit: int = 50) -> list[dict]:
        if symbol:
            rows = self._all(
                "SELECT * FROM summaries WHERE symbol=? ORDER BY call_date DESC, created_at DESC LIMIT ?",
                (symbol.upper(), limit))
        else:
            rows = self._all("SELECT * FROM summaries ORDER BY created_at DESC LIMIT ?", (limit,))
        for r in rows:
            r["data"] = json.loads(r.pop("json"))
        return rows

    def companies(self) -> list[dict]:
        return self._all(
            "SELECT symbol, COUNT(*) AS summaries, MAX(call_date) AS latest_call_date, "
            "(SELECT quarter FROM summaries s2 WHERE s2.symbol=s.symbol ORDER BY call_date DESC LIMIT 1) AS latest_quarter "
            "FROM summaries s GROUP BY symbol ORDER BY symbol")
