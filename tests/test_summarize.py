"""Unit tests for Stage 3: speaker-turn chunker, faithfulness check, and Pydantic retry."""

import json

from models import ConcallSummary, ExtractedTranscript, KeyMetric
from summarize.chunker import chunk_transcript
from summarize.faithfulness import verify_and_filter_metrics
from summarize.providers import LLMProvider
from summarize.summarizer import ConcallSummarizer


def test_chunker_splits_at_speaker_turns_with_overlap():
    turns = [f"Speaker {i}: " + ("Revenue grew steadily. " * 20) for i in range(12)]
    text = "\n\n".join(turns)
    chunks = chunk_transcript(text, target_chars=1500, overlap_chars=400)
    assert len(chunks) >= 3
    # Every chunk starts cleanly on a Speaker turn.
    for chunk in chunks:
        assert chunk.startswith("Speaker ")
    # Adjacent chunks share at least one overlapping turn.
    assert "Speaker 2:" in chunks[0] or "Speaker 3:" in chunks[1]


def test_faithfulness_drops_hallucinated_numbers():
    source = "Consolidated revenue was Rs 64,230 crore, up 7.5% YoY. Operating margin stood at 24.1%."
    summary = ConcallSummary(
        company="TCS",
        scrip_code="532540",
        nse_symbol="TCS",
        quarter="Q2FY27",
        call_date="2026-10-08",
        source="NSE",
        source_url="https://example.com/tcs.pdf",
        tldr=["Revenue grew 7.5% YoY."],
        key_metrics=[
            KeyMetric(metric="Revenue", value="Rs 64,230 crore", context="Consolidated"),
            KeyMetric(metric="Operating Margin", value="24.1%", context="EBIT"),
            KeyMetric(metric="Fake EPS", value="Rs 999.99", context="Hallucinated"),
        ],
    )
    checked = verify_and_filter_metrics(summary, source)
    kept_names = [m.metric for m in checked.key_metrics]
    assert kept_names == ["Revenue", "Operating Margin"]
    assert len(checked.faithfulness_warnings) == 1
    assert "999.99" in checked.faithfulness_warnings[0]


class _FlakyMockProvider(LLMProvider):
    """Returns invalid JSON once on reduce, then valid JSON on retry."""

    def __init__(self):
        self.calls = 0

    def complete_json(self, system_prompt: str, user_prompt: str) -> str:
        self.calls += 1
        if "Chunk extractions" in user_prompt:
            if self.calls == 2:
                return "{invalid json"
            return json.dumps(
                {
                    "tldr": ["Revenue rose 10% YoY.", "Margins held steady at 20%."],
                    "management_commentary": ["Strong demand in BFSI."],
                    "guidance": [],
                    "segment_performance": [{"segment": "BFSI", "notes": "10% growth"}],
                    "key_metrics": [{"metric": "Revenue growth", "value": "10%", "context": "YoY"}],
                    "notable_qa": [{"question": "Margin outlook?", "answer": "Stable at 20%", "asked_by": "Analyst A"}],
                    "risks": ["Macro uncertainty"],
                    "tone": {"label": "cautiously optimistic", "score": 0.4, "evidence": "Steady pipeline"},
                }
            )
        return json.dumps(
            {
                "management_commentary": ["Strong demand in BFSI."],
                "guidance": [],
                "segment_performance": [{"segment": "BFSI", "notes": "10% growth"}],
                "key_metrics": [{"metric": "Revenue growth", "value": "10%", "context": "YoY"}],
                "notable_qa": [{"question": "Margin outlook?", "answer": "Stable at 20%", "asked_by": "Analyst A"}],
                "risks": ["Macro uncertainty"],
                "tone_clues": ["Steady pipeline"],
            }
        )


def test_summarizer_retries_invalid_json_and_outputs_markdown(tmp_path):
    from config import Settings

    cfg = Settings(summary_dir=tmp_path)
    summarizer = ConcallSummarizer(provider=_FlakyMockProvider(), cfg=cfg)
    tr = ExtractedTranscript(
        filing_id=1,
        company="TCS",
        nse_symbol="TCS",
        scrip_code="532540",
        quarter="Q2FY27",
        call_date="2026-10-08",
        source="NSE",
        source_url="https://example.com/tcs.pdf",
        page_count=1,
        cleaned_text="Management (CEO): Revenue growth was 10% YoY with 20% operating margin.",
    )
    summary, md = summarizer.summarize(tr)
    assert summary.nse_symbol == "TCS"
    assert len(summary.key_metrics) == 1
    assert "# TCS (TCS)" in md
    assert (tmp_path / "TCS_1.json").exists()
    assert (tmp_path / "TCS_1.md").exists()
