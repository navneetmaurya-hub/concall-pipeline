from datetime import datetime

from app.extract import extract_document
from app.extract.cleaner import clean_pages, strip_page_numbers
from app.extract.metadata import quarter_from_filing_date, quarter_from_text
from app.extract.speakers import parse_turns
from tests.make_pdf import build


def test_page_numbers_and_headers_removed(tmp_path):
    pages = [f"Acme Ltd Transcript\n" + "\n".join(f"unique body {i}-{j}" for j in range(10)) + f"\nPage {i} of 6" for i in range(1, 7)]
    out = clean_pages(pages)
    assert "Acme Ltd Transcript" not in out and "Page 3 of 6" not in out
    assert "unique body 3-4" in out
    assert strip_page_numbers("- 4 -\nreal text") == "real text"


def test_pdf_extraction_and_speakers(tmp_path):
    pdf = build(tmp_path / "t.pdf")
    ex = extract_document(pdf, datetime(2025, 10, 28))
    assert ex.quarter == "Q2 FY26"
    assert ex.call_date == "2025-10-24"
    assert "Page 1 of" not in ex.text
    roles = {t.role for t in ex.turns}
    assert {"Moderator", "Management", "Analyst"} <= roles
    analyst = [t for t in ex.turns if t.role == "Analyst"]
    assert {t.speaker for t in analyst} == {"Vikram Shah", "Neha Iyer"}
    assert all(t.section == "qa" for t in analyst)


def test_quarter_helpers():
    assert quarter_from_text("Q1 FY25 Earnings Call") == "Q1 FY25"
    assert quarter_from_text("results for the quarter ended September 30, 2025") == "Q2 FY26"
    assert quarter_from_text("results for the quarter ended March 31, 2025") == "Q4 FY25"
    assert quarter_from_filing_date(datetime(2025, 7, 30)) == "Q1 FY26"
    assert quarter_from_filing_date(datetime(2026, 1, 20)) == "Q3 FY26"
    assert quarter_from_filing_date(datetime(2026, 5, 10)) == "Q4 FY26"


def test_no_speaker_structure_falls_back():
    turns = parse_turns("just a blob of text without any labels at all")
    assert len(turns) == 1
