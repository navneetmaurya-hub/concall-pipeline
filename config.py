"""Application configuration, watched company registry, and environment loading."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


@dataclass(frozen=True)
class CompanyConfig:
    """Static mapping between NSE symbol, BSE scrip code, and canonical name."""

    nse_symbol: str
    bse_scrip_code: str
    name: str
    sector: str
    aliases: tuple[str, ...] = field(default_factory=tuple)

    @property
    def normalized_name(self) -> str:
        """Canonical lowercase key used for cross-exchange de-duplication."""
        return "".join(ch for ch in self.name.lower() if ch.isalnum())


# Configurable watchlist spread across major Indian equity sectors.
WATCHED_COMPANIES: tuple[CompanyConfig, ...] = (
    CompanyConfig(
        nse_symbol="HDFCBANK",
        bse_scrip_code="500180",
        name="HDFC Bank",
        sector="Banking",
        aliases=("hdfc bank limited", "hdfc bank ltd"),
    ),
    CompanyConfig(
        nse_symbol="MARUTI",
        bse_scrip_code="532500",
        name="Maruti Suzuki",
        sector="Automobile",
        aliases=("maruti suzuki india limited", "maruti suzuki india ltd"),
    ),
    CompanyConfig(
        nse_symbol="SUNPHARMA",
        bse_scrip_code="524715",
        name="Sun Pharma",
        sector="Pharmaceuticals",
        aliases=("sun pharmaceutical industries limited", "sun pharmaceutical industries ltd"),
    ),
    CompanyConfig(
        nse_symbol="TCS",
        bse_scrip_code="532540",
        name="TCS",
        sector="IT Services",
        aliases=("tata consultancy services limited", "tata consultancy services ltd"),
    ),
    CompanyConfig(
        nse_symbol="INFY",
        bse_scrip_code="500209",
        name="Infosys",
        sector="IT Services",
        aliases=("infosys limited", "infosys ltd"),
    ),
    CompanyConfig(
        nse_symbol="LT",
        bse_scrip_code="500510",
        name="Larsen & Toubro",
        sector="Infrastructure",
        aliases=("larsen and toubro limited", "larsen & toubro limited", "l&t"),
    ),
    CompanyConfig(
        nse_symbol="RELIANCE",
        bse_scrip_code="500325",
        name="Reliance Industries",
        sector="Energy & Retail",
        aliases=("reliance industries limited", "reliance industries ltd"),
    ),
)

COMPANY_BY_SYMBOL: dict[str, CompanyConfig] = {c.nse_symbol: c for c in WATCHED_COMPANIES}
COMPANY_BY_SCRIP: dict[str, CompanyConfig] = {c.bse_scrip_code: c for c in WATCHED_COMPANIES}


@dataclass(frozen=True)
class Settings:
    """Runtime settings sourced from environment variables with safe defaults."""

    llm_provider: str = os.getenv("LLM_PROVIDER", "gemini").strip().lower()
    gemini_api_key: str = os.getenv("GEMINI_API_KEY", "").strip()
    gemini_model: str = os.getenv("GEMINI_MODEL", "gemini-3.8-flash").strip()

    groq_api_key: str = os.getenv("GROQ_API_KEY", "").strip()
    groq_model: str = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile").strip()

    openai_api_key: str = os.getenv("OPENAI_API_KEY", "").strip()
    openai_base_url: str = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").strip().rstrip("/")
    openai_model: str = os.getenv("OPENAI_MODEL", "gpt-4o-mini").strip()

    poll_interval_seconds: int = int(os.getenv("POLL_INTERVAL_SECONDS", "60"))
    poll_jitter_seconds: int = int(os.getenv("POLL_JITTER_SECONDS", "10"))
    request_timeout_seconds: float = float(os.getenv("REQUEST_TIMEOUT_SECONDS", "20"))
    backfill_days: int = int(os.getenv("BACKFILL_DAYS", "120"))

    database_path: Path = BASE_DIR / os.getenv("DATABASE_PATH", "cache/pipeline.db")
    cache_dir: Path = BASE_DIR / os.getenv("CACHE_DIR", "cache/filings")
    output_dir: Path = BASE_DIR / os.getenv("OUTPUT_DIR", "cache/extracted")
    summary_dir: Path = BASE_DIR / os.getenv("SUMMARY_DIR", "cache/summaries")
    samples_dir: Path = BASE_DIR / "samples"

    host: str = os.getenv("HOST", "127.0.0.1")
    port: int = int(os.getenv("PORT", "8000"))
    log_level: str = os.getenv("LOG_LEVEL", "INFO").upper()


settings = Settings()


def ensure_directories(cfg: Settings = settings) -> None:
    """Create local cache and output folders if they do not exist."""
    for folder in (cfg.database_path.parent, cfg.cache_dir, cfg.output_dir, cfg.summary_dir, cfg.samples_dir):
        folder.mkdir(parents=True, exist_ok=True)


def configure_logging(level: str = settings.log_level) -> None:
    """Configure consistent standard-library logging across all stages."""
    logging.basicConfig(
        level=getattr(logging, level, logging.INFO),
        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
