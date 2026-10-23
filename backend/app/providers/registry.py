"""Builds the configured providers. The only place that knows concrete provider classes."""

from functools import lru_cache

from app.config import get_settings
from app.providers.base import LLMProvider
from app.providers.resilience import ResilientLLM


@lru_cache
def get_llm() -> LLMProvider:
    s = get_settings()
    if s.llm_provider == "gemini":
        from app.providers.gemini_llm import GeminiLLM

        return ResilientLLM(GeminiLLM(s.gemini_api_key, s.llm_model, s.llm_thinking_level))
    from app.providers.fake_llm import FakeLLM

    return ResilientLLM(FakeLLM(), retries=0)
