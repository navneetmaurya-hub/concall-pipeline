from datetime import datetime

from app.ingest.classifier import classify
from app.models import Announcement


def ann(subject, pdf="http://x/a.pdf", cat=""):
    return Announcement("BSE", "1", "TCS", "532540", "TCS", subject, cat, datetime.now(), pdf)


def test_transcript():
    assert classify(ann("Transcript of Earnings Call Q2 FY26")) == "transcript"


def test_transcript_without_pdf_is_ignored():
    assert classify(ann("Transcript of Earnings Call", pdf=None)) is None


def test_audio_only():
    assert classify(ann("Audio recording of Analyst Meet / Earnings Call", pdf=None)) == "audio"


def test_unrelated():
    assert classify(ann("Board Meeting Outcome")) is None
    assert classify(ann("Intimation of schedule of Analyst / Investor Meet")) is None
