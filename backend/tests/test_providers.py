import asyncio
from collections.abc import AsyncIterator

import pytest

from app.providers.base import Message, ProviderError, track_usage
from app.providers.fake_llm import TEXT, FakeLLM
from app.providers.resilience import ResilientLLM, backoff_delay
from app.schemas.ai import AnswerAssessment

MSGS = [Message("user", "hi")]
OK = AnswerAssessment(classification="complete", confidence=0.9)


async def test_structured_retries_transient_errors_then_succeeds() -> None:
    fake = FakeLLM()
    fake.queue(AnswerAssessment, ProviderError("fake", "503", retryable=True), OK)
    llm = ResilientLLM(fake, retries=2)
    assert (await llm.structured(MSGS, AnswerAssessment)).classification == "complete"
    assert len(fake.calls) == 2


async def test_structured_does_not_retry_permanent_errors() -> None:
    fake = FakeLLM()
    fake.queue(AnswerAssessment, ProviderError("fake", "400", retryable=False), OK)
    with pytest.raises(ProviderError):
        await ResilientLLM(fake, retries=2).structured(MSGS, AnswerAssessment)
    assert len(fake.calls) == 1


async def test_structured_timeout_becomes_retryable_provider_error() -> None:
    class Slow(FakeLLM):
        async def structured(self, *a, **k):  # type: ignore[no-untyped-def]
            await asyncio.sleep(1)

    with pytest.raises(ProviderError, match="timed out") as exc:
        await ResilientLLM(Slow(), structured_timeout_s=0.01, retries=0).structured(
            MSGS, AnswerAssessment
        )
    assert exc.value.retryable


async def test_stream_retries_only_before_first_token() -> None:
    fake = FakeLLM()
    fake.queue(TEXT, ProviderError("fake", "503", retryable=True), "hello there")
    out = [t async for t in ResilientLLM(fake, retries=1).stream_text(MSGS)]
    assert "".join(out) == "hello there"


async def test_stream_failure_after_first_token_is_not_replayed() -> None:
    class Breaks:
        name = "breaks"
        attempts = 0

        async def stream_text(self, *a, **k) -> AsyncIterator[str]:  # type: ignore[no-untyped-def]
            Breaks.attempts += 1
            yield "partial "
            raise ProviderError("breaks", "connection reset", retryable=True)

    chunks: list[str] = []
    with pytest.raises(ProviderError):
        async for t in ResilientLLM(Breaks(), retries=3).stream_text(MSGS):  # type: ignore[arg-type]
            chunks.append(t)
    assert chunks == ["partial "] and Breaks.attempts == 1


async def test_usage_tracking_is_isolated_between_tasks() -> None:
    fake = FakeLLM()

    async def work(n: int) -> int:
        with track_usage() as u:
            for _ in range(n):
                await fake.structured(MSGS, AnswerAssessment)
                await asyncio.sleep(0)  # let the other task interleave
            return u.calls

    assert await asyncio.gather(work(1), work(3)) == [1, 3]


def test_backoff_is_bounded() -> None:
    assert all(0 <= backoff_delay(a) <= 4.0 for a in range(10))


async def test_rate_limit_waits_for_server_suggested_delay() -> None:
    fake = FakeLLM()
    fake.queue(
        AnswerAssessment, ProviderError("fake", "429", retryable=True, retry_after_s=0.05), OK
    )
    start = asyncio.get_running_loop().time()
    await ResilientLLM(fake, retries=1).structured(MSGS, AnswerAssessment)
    assert asyncio.get_running_loop().time() - start >= 0.05


async def test_rate_limit_longer_than_caller_patience_fails_fast() -> None:
    fake = FakeLLM()
    fake.queue(AnswerAssessment, ProviderError("fake", "429", retryable=True, retry_after_s=30), OK)
    with pytest.raises(ProviderError):
        await ResilientLLM(fake, retries=3, max_retry_after_s=10).structured(MSGS, AnswerAssessment)
    assert len(fake.calls) == 1


async def test_stream_first_token_timeout_is_not_retried() -> None:
    class Hangs:
        name = "hangs"
        attempts = 0

        async def stream_text(self, *a, **k) -> AsyncIterator[str]:  # type: ignore[no-untyped-def]
            Hangs.attempts += 1
            await asyncio.sleep(5)
            yield "never"

    llm = ResilientLLM(Hangs(), first_token_timeout_s=0.05, retries=3)  # type: ignore[arg-type]
    with pytest.raises(ProviderError, match="timed out"):
        async for _ in llm.stream_text(MSGS):
            pass
    assert Hangs.attempts == 1  # waiting again on a slow service only doubles the silence
