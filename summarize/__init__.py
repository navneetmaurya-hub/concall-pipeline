"""Stage 3: Speaker-turn chunking, map-reduce LLM summarization, and number faithfulness checks."""

from summarize.summarizer import ConcallSummarizer, render_markdown

__all__ = ["ConcallSummarizer", "render_markdown"]
