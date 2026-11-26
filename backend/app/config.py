"""Application settings, loaded from environment variables / the repo-root .env file."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env", env_file_encoding="utf-8", extra="ignore"
    )

    app_env: Literal["development", "test", "production"] = "development"
    jwt_secret: str = Field(min_length=16)
    # Secure (HTTPS-only) cookies. Defaults to on in production; can be forced off to test the
    # production images over plain http://localhost.
    cookie_secure: bool | None = None
    # Public URL prefix the browser uses to reach this API. Both the Vite dev server and the
    # production nginx proxy serve it under /api. Cookie paths must use the PUBLIC path, or the
    # browser won't send the refresh cookie. Empty when clients call the API directly.
    public_path_prefix: str = "/api"
    # Background jobs re-queue themselves on a transient AI outage (e.g. a 503 overload)
    # instead of failing after a few seconds of retries. Delay grows per attempt.
    job_retry_delay_s: float = 30.0
    access_token_ttl_s: int = 15 * 60
    refresh_token_ttl_s: int = 7 * 24 * 3600
    ws_token_ttl_s: int = 60

    database_url: str = "postgresql+asyncpg://probe:probe@localhost:5433/probe"
    redis_url: str = "redis://localhost:6379/0"
    # Each voice turn does several short DB writes; sized from load tests.
    db_pool_size: int = 20
    db_max_overflow: int = 20

    llm_provider: Literal["fake", "openai", "gemini"] = "fake"
    stt_provider: Literal["fake", "whisper"] = "fake"
    tts_provider: Literal["fake", "piper"] = "fake"
    openai_api_key: str = ""
    gemini_api_key: str = ""
    llm_model: str = ""
    # Reasoning models "think" before answering. Higher levels add seconds of latency, which a
    # real-time interviewer cannot afford. "minimal" = the fastest the provider offers.
    llm_thinking_level: Literal["minimal", "low", "medium", "high"] = "minimal"

    # Local speech. "auto" uses the GPU when CUDA is available, else CPU.
    # Finals use the model that follows vocabulary hints (resume terms); live captions use the
    # fastest one.
    stt_model: str = "small.en"
    stt_partial_model: str = "distil-small.en"
    stt_cpu_model: str = "base.en"
    stt_device: Literal["auto", "cuda", "cpu"] = "auto"
    tts_voice: Path = REPO_ROOT / "models" / "piper" / "en_US-lessac-medium.onnx"
    models_dir: Path = REPO_ROOT / "models"

    # Abuse and cost control (app/services/limits.py)
    sessions_per_hour: int = 10
    practice_per_hour: int = 30
    # Collaborative practice rooms.
    rooms_per_hour: int = 20
    room_joins_per_10_min: int = 30  # per client IP: guests have no account to limit
    room_token_ttl_s: int = 4 * 3600
    room_max_participants: int = 8
    room_max_frame_bytes: int = 256 * 1024
    room_max_updates: int = 50_000
    room_idle_ttl_s: int = 7 * 24 * 3600
    ws_tokens_per_10_min: int = 30
    daily_interview_minutes: int = 90
    daily_llm_tokens: int = 300_000
    # USD per 1M tokens: 0 on the free tier; set from your provider's pricing page.
    llm_price_input_per_m: float = 0.0
    llm_price_output_per_m: float = 0.0

    storage_backend: Literal["local", "s3"] = "local"
    storage_dir: Path = REPO_ROOT / "storage"
    s3_bucket: str = ""
    aws_region: str = "ap-south-1"
    max_resume_bytes: int = 5 * 1024 * 1024
    max_resume_pages: int = 4

    @model_validator(mode="after")
    def _check_provider_config(self) -> "Settings":
        # Fail at startup with a clear message rather than on the first request.
        if self.llm_provider == "openai" and not (self.openai_api_key and self.llm_model):
            raise ValueError("LLM_PROVIDER=openai requires OPENAI_API_KEY and LLM_MODEL in .env")
        if self.llm_provider == "gemini" and not (self.gemini_api_key and self.llm_model):
            raise ValueError("LLM_PROVIDER=gemini requires GEMINI_API_KEY and LLM_MODEL in .env")
        if self.storage_backend == "s3" and not self.s3_bucket:
            raise ValueError("STORAGE_BACKEND=s3 requires S3_BUCKET")
        if self.app_env == "production" and self.jwt_secret.startswith("change-me"):
            raise ValueError("Set a real JWT_SECRET in production")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
