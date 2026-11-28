"""SQLite persistence for filing deduplication, resume-on-restart, and summaries."""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any, Optional

from models import ConcallSummary, FilingCandidate, utc_now_iso


class PipelineDB:
    """Thread-safe SQLite store tracking seen filings and completed summaries."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                PRAGMA journal_mode=WAL;

                CREATE TABLE IF NOT EXISTS filings (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    dedup_key TEXT NOT NULL UNIQUE,
                    pdf_sha256 TEXT,
                    company TEXT NOT NULL,
                    nse_symbol TEXT NOT NULL,
                    scrip_code TEXT NOT NULL,
                    quarter TEXT NOT NULL,
                    call_date TEXT NOT NULL,
                    source TEXT NOT NULL,
                    source_url TEXT,
                    subject TEXT NOT NULL,
                    status TEXT NOT NULL,
                    pdf_path TEXT,
                    extracted_path TEXT,
                    summary_json_path TEXT,
                    summary_md_path TEXT,
                    error_message TEXT,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    last_checked_at TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE UNIQUE INDEX IF NOT EXISTS idx_filings_pdf_sha256
                    ON filings(pdf_sha256) WHERE pdf_sha256 IS NOT NULL;

                CREATE TABLE IF NOT EXISTS summaries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    filing_id INTEGER NOT NULL UNIQUE REFERENCES filings(id),
                    company TEXT NOT NULL,
                    nse_symbol TEXT NOT NULL,
                    scrip_code TEXT NOT NULL,
                    quarter TEXT NOT NULL,
                    call_date TEXT NOT NULL,
                    source TEXT NOT NULL,
                    source_url TEXT NOT NULL,
                    summary_json TEXT NOT NULL,
                    markdown_text TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def get_by_dedup_key(self, dedup_key: str) -> Optional[dict[str, Any]]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM filings WHERE dedup_key = ?", (dedup_key,)).fetchone()
            return dict(row) if row else None

    def get_by_sha256(self, pdf_sha256: str) -> Optional[dict[str, Any]]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM filings WHERE pdf_sha256 = ?", (pdf_sha256,)).fetchone()
            return dict(row) if row else None

    def get_filing(self, filing_id: int) -> Optional[dict[str, Any]]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM filings WHERE id = ?", (filing_id,)).fetchone()
            return dict(row) if row else None

    def upsert_candidate(self, candidate: FilingCandidate, status: str) -> int:
        """Insert a newly discovered filing or return existing row id."""
        now = utc_now_iso()
        with self._lock:
            existing = self._conn.execute(
                "SELECT id, status FROM filings WHERE dedup_key = ?",
                (candidate.dedup_key,),
            ).fetchone()
            if existing:
                # If an audio/intimation filing later gets a PDF transcript, upgrade it.
                if existing["status"] == "pending_transcript" and status != "pending_transcript":
                    self._conn.execute(
                        """
                        UPDATE filings
                        SET source = ?, source_url = ?, subject = ?, status = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (candidate.source, candidate.attachment_url or "", candidate.subject, status, now, existing["id"]),
                    )
                    self._conn.commit()
                return int(existing["id"])

            cur = self._conn.execute(
                """
                INSERT INTO filings (
                    dedup_key, company, nse_symbol, scrip_code, quarter, call_date,
                    source, source_url, subject, status, last_checked_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    candidate.dedup_key,
                    candidate.company,
                    candidate.nse_symbol,
                    candidate.scrip_code,
                    candidate.quarter,
                    candidate.call_date,
                    candidate.source,
                    candidate.attachment_url or "",
                    candidate.subject,
                    status,
                    now,
                    now,
                    now,
                ),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def mark_downloaded(self, filing_id: int, pdf_path: str, pdf_sha256: str) -> bool:
        """Record PDF path & hash. Returns False if exact PDF bytes were already seen."""
        now = utc_now_iso()
        with self._lock:
            dup = self._conn.execute(
                "SELECT id, status FROM filings WHERE pdf_sha256 = ? AND id != ?",
                (pdf_sha256, filing_id),
            ).fetchone()
            if dup:
                # Cross-exchange duplicate detected by content hash; keep first record.
                self._conn.execute(
                    "UPDATE filings SET status = 'duplicate', error_message = ?, updated_at = ? WHERE id = ?",
                    (f"Duplicate of filing #{dup['id']}", now, filing_id),
                )
                self._conn.commit()
                return False

            self._conn.execute(
                """
                UPDATE filings
                SET pdf_path = ?, pdf_sha256 = ?, status = 'downloaded', updated_at = ?
                WHERE id = ?
                """,
                (pdf_path, pdf_sha256, now, filing_id),
            )
            self._conn.commit()
            return True

    def update_status(
        self,
        filing_id: int,
        status: str,
        *,
        extracted_path: Optional[str] = None,
        summary_json_path: Optional[str] = None,
        summary_md_path: Optional[str] = None,
        error_message: Optional[str] = None,
        increment_attempts: bool = False,
    ) -> None:
        now = utc_now_iso()
        with self._lock:
            row = self._conn.execute("SELECT attempts FROM filings WHERE id = ?", (filing_id,)).fetchone()
            attempts = int(row["attempts"]) + (1 if increment_attempts else 0) if row else 0
            self._conn.execute(
                """
                UPDATE filings
                SET status = ?,
                    extracted_path = COALESCE(?, extracted_path),
                    summary_json_path = COALESCE(?, summary_json_path),
                    summary_md_path = COALESCE(?, summary_md_path),
                    error_message = ?,
                    attempts = ?,
                    last_checked_at = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    status,
                    extracted_path,
                    summary_json_path,
                    summary_md_path,
                    error_message,
                    attempts,
                    now,
                    now,
                    filing_id,
                ),
            )
            self._conn.commit()

    def list_resumable_filings(self) -> list[dict[str, Any]]:
        """Filings downloaded/extracted (or failed < 3 times) that haven't finished summarizing."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM filings
                WHERE status IN ('downloaded', 'extracted')
                   OR (status = 'failed' AND pdf_path IS NOT NULL AND attempts < 3)
                ORDER BY id ASC
                """
            ).fetchall()
            return [dict(r) for r in rows]

    def list_pending_transcripts(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM filings WHERE status = 'pending_transcript' ORDER BY id DESC"
            ).fetchall()
            return [dict(r) for r in rows]

    def save_summary(self, filing_id: int, summary: ConcallSummary, markdown_text: str) -> ConcallSummary:
        now = utc_now_iso()
        with self._lock:
            existing = self._conn.execute(
                "SELECT id FROM summaries WHERE filing_id = ?",
                (filing_id,),
            ).fetchone()
            if existing:
                summary.id = int(existing["id"])
                summary.filing_id = filing_id
                self._conn.execute(
                    "UPDATE summaries SET summary_json = ?, markdown_text = ?, created_at = ? WHERE id = ?",
                    (summary.model_dump_json(), markdown_text, now, summary.id),
                )
            else:
                summary.filing_id = filing_id
                cur = self._conn.execute(
                    """
                    INSERT INTO summaries (
                        filing_id, company, nse_symbol, scrip_code, quarter, call_date,
                        source, source_url, summary_json, markdown_text, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        filing_id,
                        summary.company,
                        summary.nse_symbol,
                        summary.scrip_code,
                        summary.quarter,
                        summary.call_date,
                        summary.source,
                        summary.source_url,
                        summary.model_dump_json(),
                        markdown_text,
                        now,
                    ),
                )
                summary.id = int(cur.lastrowid)
                # Persist the assigned summary id inside the JSON blob as well.
                self._conn.execute(
                    "UPDATE summaries SET summary_json = ? WHERE id = ?",
                    (summary.model_dump_json(), summary.id),
                )
            self._conn.commit()
            return summary

    def list_summaries(self, nse_symbol: Optional[str] = None) -> list[dict[str, Any]]:
        with self._lock:
            if nse_symbol:
                rows = self._conn.execute(
                    "SELECT * FROM summaries WHERE nse_symbol = ? ORDER BY call_date DESC, id DESC",
                    (nse_symbol.upper(),),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM summaries ORDER BY call_date DESC, id DESC"
                ).fetchall()
            result = []
            for r in rows:
                item = json.loads(r["summary_json"])
                item["id"] = r["id"]
                item["filing_id"] = r["filing_id"]
                result.append(item)
            return result

    def get_summary(self, summary_id: int) -> Optional[dict[str, Any]]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM summaries WHERE id = ?", (summary_id,)).fetchone()
            if not row:
                return None
            item = json.loads(row["summary_json"])
            item["id"] = row["id"]
            item["filing_id"] = row["filing_id"]
            item["markdown"] = row["markdown_text"]
            return item

    def list_filings_status(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, company, nse_symbol, quarter, call_date, source, status, error_message, updated_at FROM filings ORDER BY id DESC LIMIT 50"
            ).fetchall()
            return [dict(r) for r in rows]
