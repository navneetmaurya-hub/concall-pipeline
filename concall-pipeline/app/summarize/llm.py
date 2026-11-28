"""LLM provider abstraction. Swap providers via LLM_PROVIDER in .env."""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from abc import ABC, abstractmethod

import httpx

from ..config import Settings

log = logging.getLogger("summarize.llm")


class LLMError(RuntimeError):
    pass


def parse_json_loose(text: str) -> dict:
    """Parse JSON even if the model wrapped it in ```fences``` or added chatter."""
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t, flags=re.I)
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        a, b = t.find("{"), t.rfind("}")
        if a != -1 and b > a:
            return json.loads(t[a : b + 1])
        raise


class LLMProvider(ABC):
    name = "base"
    model = ""

    def __init__(self, min_interval_s: float = 0.0):
        self._min_interval = min_interval_s
        self._last = 0.0
        self._lock = asyncio.Lock()

    async def _throttle(self) -> None:
        async with self._lock:
            gap = self._min_interval - (time.monotonic() - self._last)
            if gap > 0:
                await asyncio.sleep(gap)
            self._last = time.monotonic()

    @abstractmethod
    async def _call(self, system: str, user: str) -> str: ...

    async def complete_json(self, system: str, user: str, retries: int = 4) -> dict:
        """Call the model, retrying on rate limits / transient errors / bad JSON."""
        last: Exception | None = None
        for attempt in range(retries + 1):
            await self._throttle()
            try:
                return parse_json_loose(await self._call(system, user))
            except json.JSONDecodeError as e:
                last = e
                log.warning("model returned invalid JSON (attempt %d)", attempt + 1)
            except (httpx.HTTPError, LLMError) as e:
                last = e
                log.warning("LLM call failed (%s) attempt %d", e, attempt + 1)
                await asyncio.sleep(min(5 * 2 ** attempt, 60))
        raise LLMError(f"LLM failed after {retries + 1} attempts: {last}")


class GeminiProvider(LLMProvider):
    name = "gemini"

    def __init__(self, api_key: str, model: str, min_interval_s: float):
        super().__init__(min_interval_s)
        if not api_key:
            raise LLMError("GEMINI_API_KEY is not set")
        self.model, self._key = model, api_key

    async def _call(self, system: str, user: str) -> str:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"temperature": 0, "responseMimeType": "application/json"},
        }
        async with httpx.AsyncClient(timeout=180) as c:
            r = await c.post(url, params={"key": self._key}, json=body)
        if r.status_code == 429 or r.status_code >= 500:
            raise LLMError(f"HTTP {r.status_code}")
        r.raise_for_status()
        try:
            return r.json()["candidates"][0]["content"]["parts"][0]["text"]
        except (KeyError, IndexError) as e:
            raise LLMError(f"unexpected Gemini response: {r.text[:200]}") from e


class OpenAICompatProvider(LLMProvider):
    """Works for Groq, OpenRouter, Together, vLLM... anything with /chat/completions."""

    name = "openai_compat"

    def __init__(self, api_key: str, model: str, base_url: str, min_interval_s: float, label: str = "openai_compat"):
        super().__init__(min_interval_s)
        if not api_key or not base_url or not model:
            raise LLMError("API key, base URL and model are required for this provider")
        self.name, self.model, self._key, self._base = label, model, api_key, base_url.rstrip("/")

    async def _call(self, system: str, user: str) -> str:
        body = {
            "model": self.model,
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        }
        async with httpx.AsyncClient(timeout=180) as c:
            r = await c.post(f"{self._base}/chat/completions", json=body,
                             headers={"Authorization": f"Bearer {self._key}"})
        if r.status_code == 429 or r.status_code >= 500:
            raise LLMError(f"HTTP {r.status_code}")
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"]


class MockProvider(LLMProvider):
    """Deterministic, extractive stand-in so the whole pipeline runs without an API key.
    NOT a real summariser - for tests and demos only."""

    name = "mock"
    model = "mock-extractive"

    async def _call(self, system: str, user: str) -> str:
        if "TASK: MAP" in user:
            return json.dumps(self._map(user))
        return json.dumps(self._reduce(user))

    @staticmethod
    def _sentences(text: str) -> list[str]:
        return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if 25 < len(s.strip()) < 300]

    def _map(self, user: str) -> dict:
        body = user.split("<transcript>")[-1].split("</transcript>")[0]
        out: dict = {k: [] for k in ("commentary", "guidance", "segments", "metrics", "qa", "risks", "tone")}
        for s in self._sentences(re.sub(r"\[[A-Za-z]+\] [^:]+:", "", body)):
            q = s[:180]
            num = re.search(r"(?:Rs\.?|₹)?\s?\d[\d,\.]*\s?(?:%|crore|cr|bps|million|billion|lakh)", s, re.I)
            if num:
                out["metrics"].append({"metric": "Figure mentioned", "value": num.group(0).strip(),
                                       "context": s[:150], "quote": q})
            if re.search(r"\b(expect|guidance|outlook|target|going forward|aim)\b", s, re.I):
                out["guidance"].append({"text": s, "quote": q})
            if re.search(r"\b(risk|concern|headwind|pressure|challenge|volatil)", s, re.I):
                out["risks"].append({"text": s, "quote": q})
            if re.search(r"\b(pleased|strong|growth|performance|momentum)\b", s, re.I) and len(out["commentary"]) < 4:
                out["commentary"].append({"text": s, "quote": q})
        lines = [l for l in body.splitlines() if l.startswith("[")]
        for i in range(len(lines) - 1):
            if lines[i].startswith("[Analyst]") and lines[i + 1].startswith("[Management]"):
                who = lines[i].split("]", 1)[1].split(":", 1)[0].strip()
                qn = lines[i].split(":", 1)[1].strip()[:250]
                an = lines[i + 1].split(":", 1)[1].strip()[:300]
                out["qa"].append({"question": qn, "answer": an, "asked_by": who, "quote": qn[:150]})
        return out

    def _reduce(self, user: str) -> dict:
        facts = json.loads(user.split("<facts>")[-1].split("</facts>")[0])
        texts = lambda k: [x["text"] for x in facts.get(k, [])]  # noqa: E731
        comm, guid = texts("commentary"), texts("guidance")
        return {
            "tldr": (comm + guid)[:4] or ["(mock) no extractable highlights"],
            "management_commentary": comm[:6],
            "guidance": guid[:6],
            "segment_performance": [],
            "key_metrics": [{"metric": m["metric"], "value": m["value"], "context": m.get("context", ""),
                             "evidence_quote": m.get("quote", "")} for m in facts.get("metrics", [])[:10]],
            "notable_qa": [{k: q[k] for k in ("question", "answer", "asked_by")} for q in facts.get("qa", [])[:4]],
            "risks": texts("risks")[:6],
            "sentiment": {"score": 0.0, "label": "neutral", "rationale": "mock provider"},
        }


def build_provider(s: Settings) -> LLMProvider:
    p = s.llm_provider
    if p == "mock":
        return MockProvider(0)
    if p == "gemini":
        return GeminiProvider(s.llm_api_key, s.llm_model, s.llm_min_interval_s)
    if p in ("groq", "openai_compat"):
        return OpenAICompatProvider(s.llm_api_key, s.llm_model, s.llm_base_url, s.llm_min_interval_s, label=p)
    raise LLMError(f"unknown LLM_PROVIDER '{p}'")
