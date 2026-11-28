"""Central settings. Secrets come from environment variables only."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import yaml

try:  # .env is optional
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass

ROOT = Path(__file__).resolve().parent.parent

# Provider defaults. Free tiers differ a lot in rate limits, so chunk size and
# call spacing are tuned per provider (override with env vars).
PROVIDER_DEFAULTS = {
    "gemini": {"model": "gemini-2.5-flash", "chunk_chars": 24000, "min_interval": 5.0},
    "groq": {"model": "llama-3.3-70b-versatile", "chunk_chars": 8000, "min_interval": 8.0},
    "openai_compat": {"model": "", "chunk_chars": 12000, "min_interval": 2.0},
    "mock": {"model": "mock", "chunk_chars": 12000, "min_interval": 0.0},
}


@dataclass
class Company:
    symbol: str
    name: str
    scrip_code: str = ""
    sector: str = ""


@dataclass
class Settings:
    companies: list[Company]
    data_dir: Path
    poll_interval_s: int = 90
    poll_jitter_s: int = 15
    lookback_days_initial: int = 45
    lookback_days_poll: int = 3
    min_request_interval_s: float = 1.5
    nse_enabled: bool = True
    bse_enabled: bool = True
    max_attempts: int = 3
    watcher_enabled: bool = True
    llm_provider: str = "mock"
    llm_model: str = ""
    llm_api_key: str = ""
    llm_base_url: str = ""
    llm_min_interval_s: float = 5.0
    chunk_chars: int = 24000
    extra: dict = field(default_factory=dict)

    @property
    def db_path(self) -> Path:
        return self.data_dir / "pipeline.db"

    @property
    def pdf_dir(self) -> Path:
        return self.data_dir / "pdfs"

    @property
    def text_dir(self) -> Path:
        return self.data_dir / "text"

    def company_by_symbol(self, symbol: str) -> Company | None:
        for c in self.companies:
            if c.symbol.upper() == symbol.upper():
                return c
        return None

    def company_by_scrip(self, scrip: str) -> Company | None:
        for c in self.companies:
            if c.scrip_code == str(scrip):
                return c
        return None


def _env_bool(name: str, default: bool) -> bool:
    v = os.getenv(name)
    if v is None:
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    cfg_path = Path(os.getenv("CONFIG_PATH", ROOT / "config.yaml"))
    raw = yaml.safe_load(cfg_path.read_text()) or {}
    w = raw.get("watcher", {})
    p = raw.get("pipeline", {})
    companies = [Company(**c) for c in raw.get("companies", [])]

    provider = os.getenv("LLM_PROVIDER", "mock").lower()
    d = PROVIDER_DEFAULTS.get(provider, PROVIDER_DEFAULTS["openai_compat"])

    if provider == "gemini":
        key, model = os.getenv("GEMINI_API_KEY", ""), os.getenv("GEMINI_MODEL", d["model"])
        base = ""
    elif provider == "groq":
        key, model = os.getenv("GROQ_API_KEY", ""), os.getenv("GROQ_MODEL", d["model"])
        base = "https://api.groq.com/openai/v1"
    else:
        key = os.getenv("LLM_API_KEY", "")
        model = os.getenv("LLM_MODEL", d["model"])
        base = os.getenv("LLM_BASE_URL", "")

    interval = os.getenv("LLM_MIN_INTERVAL_S") or d["min_interval"]
    chunk = os.getenv("LLM_CHUNK_CHARS") or d["chunk_chars"]

    data_dir = Path(os.getenv("DATA_DIR", ROOT / "data"))
    s = Settings(
        companies=companies,
        data_dir=data_dir,
        poll_interval_s=int(os.getenv("POLL_INTERVAL_S", w.get("poll_interval_s", 90))),
        poll_jitter_s=int(w.get("poll_jitter_s", 15)),
        lookback_days_initial=int(w.get("lookback_days_initial", 45)),
        lookback_days_poll=int(w.get("lookback_days_poll", 3)),
        min_request_interval_s=float(w.get("min_request_interval_s", 1.5)),
        nse_enabled=bool(w.get("nse", True)),
        bse_enabled=bool(w.get("bse", True)),
        max_attempts=int(p.get("max_attempts", 3)),
        watcher_enabled=_env_bool("WATCHER_ENABLED", True),
        llm_provider=provider,
        llm_model=model,
        llm_api_key=key,
        llm_base_url=base,
        llm_min_interval_s=float(interval),
        chunk_chars=int(chunk),
    )
    for d_ in (s.data_dir, s.pdf_dir, s.text_dir):
        d_.mkdir(parents=True, exist_ok=True)
    return s
