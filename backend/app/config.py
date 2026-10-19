"""Application settings, loaded from environment variables / the repo-root .env file."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env", env_file_encoding="utf-8", extra="ignore"
    )

    app_env: Literal["development", "test", "production"] = "development"
    jwt_secret: str = Field(min_length=16)
    access_token_ttl_s: int = 15 * 60
    refresh_token_ttl_s: int = 7 * 24 * 3600
    ws_token_ttl_s: int = 60

    database_url: str = "postgresql+asyncpg://probe:probe@localhost:5433/probe"
    redis_url: str = "redis://localhost:6379/0"

    llm_provider: Literal["fake", "gemini"] = "fake"
    stt_provider: Literal["fake", "whisper"] = "fake"
    tts_provider: Literal["fake", "piper"] = "fake"
    gemini_api_key: str = ""
    llm_model: str = ""

    storage_dir: Path = REPO_ROOT / "storage"
    max_resume_bytes: int = 5 * 1024 * 1024
    max_resume_pages: int = 4


@lru_cache
def get_settings() -> Settings:
    return Settings()
