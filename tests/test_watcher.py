"""Unit tests for Stage 1: announcement filter, quarter inference, and deduplication."""

from pathlib import Path

from db import PipelineDB
from models import FilingCandidate
from watcher.filters import classify_announcement, infer_quarter, parse_announcement_date


def test_filter_matches_transcript_with_pdf():
    kind = classify_announcement(
        subject="Tata Consultancy Services Limited has informed the Exchange about Transcript",
        category="Analysts/Institutional Investor Meet/Con. Call Updates",
        attachment_url="https://nsearchives.nseindia.in/corporate/TCS_14102026_signed.pdf",
    )
    assert kind == "transcript"


def test_filter_marks_recording_as_pending_transcript():
    kind = classify_announcement(
        subject="HDFC Bank Limited has informed the Exchange about Link of Recording",
        category="Analysts/Institutional Investor Meet/Con. Call Updates",
        attachment_url="https://nsearchives.nseindia.in/corporate/HDFCBANK_RECORDING.pdf",
    )
    assert kind == "pending_transcript"


def test_filter_ignores_unrelated_announcements():
    kind = classify_announcement(
        subject="Board Meeting Intimation for Dividend",
        category="Board Meeting",
        attachment_url="https://example.com/dividend.pdf",
    )
    assert kind == "ignore"


def test_filter_requires_pdf_for_transcript():
    kind = classify_announcement(
        subject="Earnings Call Transcript",
        category="Earnings Call Transcript",
        attachment_url=None,
    )
    assert kind == "ignore"


def test_date_and_quarter_inference():
    dt = parse_announcement_date("14-Oct-2026 16:00:08")
    assert dt == "2026-10-14"
    assert infer_quarter("Earnings Call Transcript Q2FY27", dt) == "Q2FY27"
    # Oct call without explicit quarter infers Sep -> Q2FY27.
    assert infer_quarter("Transcript of call", dt) == "Q2FY27"


def test_sqlite_dedup_key_and_sha256(tmp_path: Path):
    db = PipelineDB(tmp_path / "test.db")
    nse = FilingCandidate(
        source="NSE",
        raw_id="1",
        company="TCS",
        normalized_company="tcs",
        nse_symbol="TCS",
        scrip_code="532540",
        subject="Transcript",
        attachment_url="https://nse.example/tcs.pdf",
        is_pdf=True,
        call_date="2026-10-14",
        quarter="Q2FY27",
    )
    bse = nse.model_copy(update={"source": "BSE", "raw_id": "2", "attachment_url": "https://bse.example/tcs.pdf"})
    assert nse.dedup_key == bse.dedup_key

    id1 = db.upsert_candidate(nse, "discovered")
    id2 = db.upsert_candidate(bse, "discovered")
    assert id1 == id2

    assert db.mark_downloaded(id1, "cache/tcs.pdf", "deadbeef" * 8) is True

    # Separate dedup_key (e.g. date off by 1 day across exchanges) still caught by PDF SHA-256.
    bse_diff_date = bse.model_copy(update={"call_date": "2026-10-15"})
    id3 = db.upsert_candidate(bse_diff_date, "discovered")
    assert id3 != id1
    assert db.mark_downloaded(id3, "cache/tcs2.pdf", "deadbeef" * 8) is False
    db.close()
