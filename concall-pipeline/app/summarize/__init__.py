"""Stage 3: transcript -> grounded structured summary (JSON + Markdown)."""
from .llm import LLMError, LLMProvider, build_provider
from .map_reduce import summarize
from .render_md import render_markdown

__all__ = ["summarize", "render_markdown", "build_provider", "LLMProvider", "LLMError"]
