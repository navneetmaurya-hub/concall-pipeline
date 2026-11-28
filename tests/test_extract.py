"""Unit tests for Stage 2: header/footer stripping, speaker normalization, Q&A split, XBRL."""

from extract.pdf_extractor import normalize_speakers, split_prepared_and_qa, strip_repeated_headers_footers
from extract.xbrl import parse_xbrl_metadata


def test_strip_repeated_headers_and_page_numbers():
    pages = [
        "Sun Pharma Q2 FY27\nPage 1 of 4\nModerator: Welcome everyone.",
        "Sun Pharma Q2 FY27\nPage 2 of 4\nRevenue grew 12% YoY.",
        "Sun Pharma Q2 FY27\nPage 3 of 4\nEBITDA margin was 28.5%.",
        "Sun Pharma Q2 FY27\nPage 4 of 4\nThank you for joining.",
    ]
    cleaned = strip_repeated_headers_footers(pages)
    joined = "\n".join(cleaned)
    assert "Sun Pharma Q2 FY27" not in joined
    assert "Page 1 of 4" not in joined
    assert "Revenue grew 12% YoY." in joined


def test_normalize_speakers_and_split_qa():
    raw = (
        "CORPORATE PARTICIPANTS\n"
        "Dilip Shanghvi\n"
        "Chairman\n"
        "ANALYSTS\n"
        "Operator: Ladies and gentlemen, welcome to the call.\n"
        "Dilip Shanghvi: Revenue rose 9% in Q2.\n"
        "Operator: We will now begin the question-and-answer session.\n"
        "Kunal Dhamesha: What is the outlook for US specialty?\n"
        "Dilip Shanghvi: We expect steady growth."
    )
    norm, speakers = normalize_speakers(raw)
    assert "Moderator:" in norm
    assert "Management (Dilip Shanghvi):" in norm
    assert "Moderator" in speakers

    prep, qa = split_prepared_and_qa(norm)
    assert "Revenue rose 9% in Q2." in prep
    assert "What is the outlook for US specialty?" in qa
    assert "What is the outlook for US specialty?" not in prep


def test_parse_xbrl_metadata():
    xml = """<?xml version="1.0" encoding="UTF-8"?>
    <xbrl>
      <NameOfTheCompany>Infosys Limited</NameOfTheCompany>
      <ScripCode>500209</ScripCode>
      <Symbol>INFY</Symbol>
      <DateOfMeeting>2026-10-23</DateOfMeeting>
      <Quarter>Q2FY27</Quarter>
    </xbrl>"""
    meta = parse_xbrl_metadata(xml)
    assert meta["company"] == "Infosys Limited"
    assert meta["scrip_code"] == "500209"
    assert meta["quarter"] == "Q2FY27"
