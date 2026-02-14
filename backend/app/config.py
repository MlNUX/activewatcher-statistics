from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(slots=True)
class Settings:
    source_db_path: Path
    analytics_db_path: Path
    rules_path: Path
    timezone_name: str
    refresh_interval_seconds: int
    llm_enabled: bool
    ollama_base_url: str
    ollama_model: str
    llm_timeout_seconds: int
    llm_confidence_threshold: float
    cors_origins: list[str]
    api_key: str | None


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_csv(name: str, default: list[str]) -> list[str]:
    raw = os.getenv(name)
    if raw is None:
        return default
    values = [item.strip() for item in raw.split(",")]
    return [item for item in values if item]


def get_settings() -> Settings:
    default_source = Path("~/.local/share/activewatcher/events.sqlite3").expanduser()
    backend_root = Path(__file__).resolve().parent.parent
    default_analytics = backend_root / "data" / "analytics.duckdb"
    default_rules = Path(__file__).resolve().parent / "classification_rules.json"
    default_cors_origins = ["http://localhost:5173", "http://127.0.0.1:5173"]

    source_db_path = Path(os.getenv("AW_SOURCE_DB", str(default_source))).expanduser()
    analytics_db_path = Path(
        os.getenv("AW_ANALYTICS_DB", str(default_analytics))
    ).expanduser()
    rules_path = Path(
        os.getenv("AW_CLASSIFICATION_RULES", str(default_rules))
    ).expanduser()
    timezone_name = os.getenv("AW_TIMEZONE", "Europe/Berlin")
    refresh_interval_seconds = int(os.getenv("AW_REFRESH_INTERVAL_SECONDS", "45"))
    cors_origins = _env_csv("AW_CORS_ORIGINS", default_cors_origins)
    api_key_raw = os.getenv("AW_API_KEY", "").strip()

    return Settings(
        source_db_path=source_db_path,
        analytics_db_path=analytics_db_path,
        rules_path=rules_path,
        timezone_name=timezone_name,
        refresh_interval_seconds=refresh_interval_seconds,
        llm_enabled=_env_bool("AW_LLM_ENABLED", True),
        ollama_base_url=os.getenv("AW_OLLAMA_BASE_URL", "http://localhost:11434"),
        ollama_model=os.getenv("AW_OLLAMA_MODEL", "qwen2.5:7b"),
        llm_timeout_seconds=int(os.getenv("AW_LLM_TIMEOUT_SECONDS", "25")),
        llm_confidence_threshold=float(
            os.getenv("AW_LLM_CONFIDENCE_THRESHOLD", "0.55")
        ),
        cors_origins=cors_origins,
        api_key=api_key_raw or None,
    )
