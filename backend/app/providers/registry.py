"""Builds the configured providers. The only place that knows concrete provider classes."""

from functools import lru_cache

from app.config import get_settings
from app.providers.base import LLMProvider
from app.providers.resilience import ResilientLLM


def build_llm(*, retries: int = 2, max_retry_after_s: float = 10.0) -> ResilientLLM:
    """Live traffic uses the defaults; batch jobs (evals) may wait longer on rate limits."""
    s = get_settings()
    if s.llm_provider == "gemini":
        from app.providers.gemini_llm import GeminiLLM

        inner: LLMProvider = GeminiLLM(s.gemini_api_key, s.llm_model, s.llm_thinking_level)
        return ResilientLLM(inner, retries=retries, max_retry_after_s=max_retry_after_s)
    from app.providers.fake_llm import FakeLLM

    return ResilientLLM(FakeLLM(), retries=0)


@lru_cache
def get_llm() -> LLMProvider:
    return build_llm()
