from datetime import datetime, timedelta

from app.db import Database
from app.models import Announcement


def a(source, ext, when, kind="transcript"):
    return Announcement(source, ext, "TCS", "532540", "TCS", "Transcript", "", when, "http://x/p.pdf", kind)


def test_dedupe_across_exchanges(tmp_path):
    db = Database(tmp_path / "t.db")
    t = datetime(2025, 10, 20, 18)
    fid, st = db.register(a("NSE", "1", t))
    assert st == "queued"
    assert db.register(a("NSE", "1", t)) == (None, "exists")
    _, st2 = db.register(a("BSE", "9", t + timedelta(hours=5)))  # same transcript on BSE
    assert st2 == "duplicate"
    _, st3 = db.register(a("NSE", "2", t + timedelta(days=90)))  # next quarter
    assert st3 == "queued"


def test_audio_superseded_by_transcript(tmp_path):
    db = Database(tmp_path / "t.db")
    t = datetime(2025, 10, 20)
    aid, st = db.register(a("BSE", "audio1", t, kind="audio"))
    assert st == "awaiting_transcript"
    db.register(a("BSE", "tr1", t + timedelta(days=5)))
    assert db.get_filing(aid)["status"] == "superseded"
