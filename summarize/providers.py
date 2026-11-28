"""Swappable LLM provider interface (Gemini free tier default, Groq / OpenAI-compatible)."""

from __future__ import annotations

import logging
import random
import threading
import time
from abc import ABC, abstractmethod

import httpx

from config import Settings, settings

logger = logging.getLogger(__name__)


class LLMError(RuntimeError):
    """Raised when an LLM provider fails after retries."""


class LLMProvider(ABC):
    """Minimal provider contract so Gemini, Groq, or OpenAI-compatible APIs swap via env."""

    @abstractmethod
    def complete_json(self, system_prompt: str, user_prompt: str) -> str:
        """Return a raw JSON string from the LLM."""


class _RateLimiter:
    """Simple thread-safe pacing queue so free-tier RPM limits aren't slammed."""

    def __init__(self, min_interval_seconds: float = 2.0) -> None:
        self.min_interval = min_interval_seconds
        self._lock = threading.Lock()
        self._last_call = 0.0

    def wait_turn(self) -> None:
        with self._lock:
            now = time.monotonic()
            wait = self.min_interval - (now - self._last_call)
            if wait > 0:
                time.sleep(wait)
            self._last_call = time.monotonic()


class GeminiProvider(LLMProvider):
    """Google Gemini REST client using GEMINI_API_KEY and rate-limit backoff."""

    API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"

    def __init__(
        self,
        api_key: str,
        model: str = "gemini-3.8-flash",
        fallback_models: tuple[str, ...] = ("gemini-3.7-flash", "gemini-3.6-flash", "gemini-2.5-flash"),
        timeout: float = 60.0,
    ) -> None:
        if not api_key:
            raise ValueError("GEMINI_API_KEY is required when LLM_PROVIDER=gemini.")
        self.api_key = api_key
        self.models = [model] + [m for m in fallback_models if m != model]
        self._client = httpx.Client(timeout=timeout)
        self._limiter = _RateLimiter(min_interval_seconds=2.0)

    def close(self) -> None:
        self._client.close()

    def complete_json(self, system_prompt: str, user_prompt: str) -> str:
        payload = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": 0.1,
                "responseMimeType": "application/json",
            },
        }
        headers = {"x-goog-api-key": self.api_key, "Content-Type": "application/json"}

        last_err: Exception | None = None
        for model_name in self.models:
            url = f"{self.API_BASE}/{model_name}:generateContent"
            for attempt in range(4):
                self._limiter.wait_turn()
                try:
                    resp = self._client.post(url, headers=headers, json=payload)
                    if resp.status_code in (429, 500, 502, 503, 504):
                        delay = min(30.0, 2.0 * (2**attempt)) + random.uniform(0.2, 1.0)
                        logger.warning(
                            "Gemini %s returned %d; backing off %.1fs (attempt %d/4)",
                            model_name,
                            resp.status_code,
                            delay,
                            attempt + 1,
                        )
                        time.sleep(delay)
                        last_err = LLMError(f"HTTP {resp.status_code}: {resp.text[:200]}")
                        continue
                    if resp.status_code == 404:
                        last_err = LLMError(f"Model {model_name} unavailable (404)")
                        break
                    resp.raise_for_status()
                    data = resp.json()
                    candidates = data.get("candidates") or []
                    if not candidates:
                        raise LLMError(f"Empty Gemini candidates: {data}")
                    parts = candidates[0].get("content", {}).get("parts", [])
                    text = "".join(p.get("text", "") for p in parts).strip()
                    if not text:
                        raise LLMError(f"Empty text in Gemini response: {data}")
                    return text
                except httpx.HTTPError as exc:
                    last_err = exc
                    time.sleep(min(20.0, 2.0 * (2**attempt)))

        raise LLMError(f"Gemini request failed across models {self.models}: {last_err}")


class OpenAICompatProvider(LLMProvider):
    """OpenAI-compatible chat completions client (supports Groq, OpenAI, Together, local vLLM)."""

    def __init__(self, api_key: str, base_url: str, model: str, timeout: float = 60.0) -> None:
        if not api_key:
            raise ValueError("API key is required for OpenAI-compatible/Groq provider.")
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self._client = httpx.Client(timeout=timeout)
        self._limiter = _RateLimiter(min_interval_seconds=1.5)

    def close(self) -> None:
        self._client.close()

    def complete_json(self, system_prompt: str, user_prompt: str) -> str:
        url = f"{self.base_url}/chat/completions"
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        payload = {
            "model": self.model,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        last_err: Exception | None = None
        for attempt in range(4):
            self._limiter.wait_turn()
            try:
                resp = self._client.post(url, headers=headers, json=payload)
                if resp.status_code in (429, 500, 502, 503, 504):
                    delay = min(30.0, 2.0 * (2**attempt)) + random.uniform(0.2, 1.0)
                    logger.warning("LLM (%s) returned %d; backing off %.1fs", self.model, resp.status_code, delay)
                    time.sleep(delay)
                    last_err = LLMError(f"HTTP {resp.status_code}: {resp.text[:200]}")
                    continue
                resp.raise_for_status()
                data = resp.json()
                return str(data["choices"][0]["message"]["content"]).strip()
            except (httpx.HTTPError, KeyError, IndexError) as exc:
                last_err = exc
                time.sleep(min(20.0, 2.0 * (2**attempt)))

        raise LLMError(f"OpenAI-compatible request failed: {last_err}")


def get_llm_provider(cfg: Settings = settings) -> LLMProvider:
    """Instantiate the configured LLM provider from environment settings."""
    provider = cfg.llm_provider.lower()
    if provider == "gemini":
        return GeminiProvider(api_key=cfg.gemini_api_key, model=cfg.gemini_model)
    if provider == "groq":
        return OpenAICompatProvider(
            api_key=cfg.groq_api_key,
            base_url="https://api.groq.com/openai/v1",
            model=cfg.groq_model,
        )
    if provider in ("openai", "openai_compat"):
        return OpenAICompatProvider(
            api_key=cfg.openai_api_key,
            base_url=cfg.openai_base_url,
            model=cfg.openai_model,
        )
    raise ValueError(f"Unsupported LLM_PROVIDER='{cfg.llm_provider}'. Expected gemini, groq, or openai_compat.")
