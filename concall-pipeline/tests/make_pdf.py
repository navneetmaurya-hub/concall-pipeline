"""Builds a synthetic concall transcript PDF (running header/footer, page numbers, speaker turns)."""
from pathlib import Path

import pymupdf as fitz  # PyMuPDF

PREPARED = [
    ("Moderator", "Ladies and gentlemen, good day and welcome to the Acme Industries Q2 FY26 earnings conference call held on 24th October 2025."),
    ("Rahul Mehta, CEO", "Thank you. We are pleased to report strong performance this quarter. Revenue grew to Rs 4,500 crore, up 12% year on year. EBITDA margin was 18.5% for the quarter. Our order book stands at Rs 9,800 crore. Going forward we expect revenue growth of 10-12% in FY26. We plan capex of Rs 600 crore this year. The industrial segment grew 15% while the consumer segment saw pressure from weak rural demand. There is a risk from raw material volatility and we remain cautious on input costs."),
    ("Anita Rao, CFO", "Thanks Rahul. Net profit stood at Rs 520 crore. Our gross debt reduced to Rs 1,200 crore. We aim to maintain margins above 18% and the board approved an interim dividend of Rs 5 per share."),
    ("Moderator", "Thank you. We will now begin the question and answer session. The first question is from Vikram Shah of Alpha Securities."),
]
QA = [
    ("Vikram Shah", "Can you tell us about the margin trajectory for the second half given raw material headwinds?"),
    ("Rahul Mehta, CEO", "We expect margins to remain above 18% in the second half. We have taken price increases and there is pressure from commodity costs but we are confident of the order book of Rs 9,800 crore converting well."),
    ("Moderator", "The next question is from Neha Iyer of Beta Capital."),
    ("Neha Iyer", "What is the capex plan and how is the consumer segment demand outlook?"),
    ("Anita Rao, CFO", "Capex will be Rs 600 crore this year, mostly in the industrial segment. Rural demand remains weak and we do not expect a recovery before the next festive season."),
    ("Moderator", "Thank you. That concludes the question and answer session."),
]
FILL = " The management team continues to focus on operational efficiency, cost discipline, and disciplined capital allocation across all business units and geographies."


def build(path: Path) -> Path:
    doc = fitz.open()
    turns = PREPARED + QA
    per_page = 2
    for p in range(0, len(turns), per_page):
        page = doc.new_page()
        page.insert_text((60, 40), "Acme Industries Ltd - Q2 FY26 Earnings Call Transcript", fontsize=9)
        y = 90
        for sp, tx in turns[p:p + per_page]:
            page.insert_textbox(fitz.Rect(60, y, 535, y + 300), f"{sp}: {tx}{FILL * 3}", fontsize=10)
            y += 320
        page.insert_text((250, 820), f"Page {p // per_page + 1} of {len(turns) // per_page}", fontsize=8)
    doc.save(path)
    return path
