"""Builds the configured providers. The only place that knows concrete provider classes."""

from functools import lru_cache

from app.config import get_settings
from app.providers.base import LLMProvider, STTProvider, TTSProvider
from app.providers.resilience import ResilientLLM
from app.voice.vad import VAD, EnergyVAD


def build_llm(
    *, retries: int = 2, max_retry_after_s: float = 10.0, structured_timeout_s: float = 20.0
) -> ResilientLLM:
    """Background work (resume parsing, plans, reports) uses the patient defaults."""
    s = get_settings()
    inner: LLMProvider
    if s.llm_provider == "openai":
        from app.providers.openai_llm import OpenAILLM

        inner = OpenAILLM(s.openai_api_key, s.llm_model, s.llm_thinking_level)
    elif s.llm_provider == "gemini":
        from app.providers.gemini_llm import GeminiLLM

        inner = GeminiLLM(s.gemini_api_key, s.llm_model, s.llm_thinking_level)
    else:
        from app.providers.fake_llm import FakeLLM

        return ResilientLLM(FakeLLM(), retries=0)
    return ResilientLLM(
        inner,
        retries=retries,
        max_retry_after_s=max_retry_after_s,
        structured_timeout_s=structured_timeout_s,
    )


@lru_cache
def get_llm() -> LLMProvider:
    return build_llm()


@lru_cache
def get_live_llm() -> LLMProvider:
    """Inside a live interview a reply is useless after ~10 s: retry once, then the session
    pauses with a clear message. Worst case ~13 s instead of ~60 s."""
    s = get_settings()
    if s.llm_provider == "fake":
        return get_llm()  # tests share one fake so they can script it
    return build_llm(retries=1, max_retry_after_s=5.0, structured_timeout_s=6.0)


@lru_cache
def get_stt() -> STTProvider:
    s = get_settings()
    if s.stt_provider == "whisper":
        from app.providers.whisper_stt import WhisperSTT

        return WhisperSTT(
            s.stt_model,
            s.stt_cpu_model,
            s.stt_device,
            s.models_dir / "whisper",
            partial_model=s.stt_partial_model,
        )
    from app.providers.fake_speech import FakeSTT

    return FakeSTT()


@lru_cache
def get_tts() -> TTSProvider:
    s = get_settings()
    if s.tts_provider == "piper":
        from app.providers.piper_tts import PiperTTS

        return PiperTTS(s.tts_voice)
    from app.providers.fake_speech import FakeTTS

    return FakeTTS()


def make_vad() -> VAD:
    """One VAD per connection: Silero keeps streaming state."""
    if get_settings().stt_provider == "whisper":
        from app.voice.vad import SileroVAD

        return SileroVAD()
    return EnergyVAD()
