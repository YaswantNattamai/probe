"""Timeouts, retries with jitter, and latency metrics for LLM providers.

`ResilientLLM` wraps any LLMProvider and satisfies the same Protocol, so callers never
know it is there.

Retry rules:
- `structured()` calls have no side effects, so they are retried on retryable errors.
- `stream_text()` is retried only if it fails fast (5xx/429) BEFORE the first token. Once
  text has been yielded (and possibly spoken), replaying it would duplicate speech; and a
  first-token *timeout* is not retried, because waiting again on a slow service only
  doubles the silence. Callers fall back instead (see engine/phrasing.py).
"""

import asyncio
import random
import time
from collections.abc import AsyncIterator, Awaitable, Callable

from app.metrics import PROVIDER_ERRORS, PROVIDER_LATENCY
from app.providers.base import (
    AgentEntry,
    AgentTurn,
    LLMProvider,
    Message,
    ProviderError,
    T,
    ToolSpec,
)


def backoff_delay(attempt: int, base_s: float = 0.25, cap_s: float = 4.0) -> float:
    """'Full jitter' exponential backoff: uniform(0, min(cap, base * 2^attempt))."""
    return random.uniform(0, min(cap_s, base_s * 2**attempt))


async def with_retries[R](
    fn: Callable[[], Awaitable[R]],
    *,
    provider: str,
    operation: str,
    timeout_s: float,
    retries: int,
    max_retry_after_s: float = 10.0,
) -> R:
    for attempt in range(retries + 1):
        start = time.perf_counter()
        try:
            async with asyncio.timeout(timeout_s):
                result = await fn()
            PROVIDER_LATENCY.labels(provider, operation).observe(time.perf_counter() - start)
            return result
        except TimeoutError as exc:
            err = ProviderError(
                provider, f"{operation} timed out after {timeout_s}s", retryable=True
            )
            err.__cause__ = exc
        except ProviderError as exc:
            err = exc
        PROVIDER_ERRORS.labels(provider, operation).inc()
        if not err.retryable or attempt == retries:
            raise err
        await asyncio.sleep(_wait_s(err, attempt, max_retry_after_s))
    raise AssertionError("unreachable")


def _wait_s(err: ProviderError, attempt: int, max_retry_after_s: float) -> float:
    """Honour a server-suggested delay (429) if it fits the caller's patience, else back off.
    Live interviews keep the cap low: waiting 30 s silently is worse than pausing with a
    clear message, which is what happens when retries run out."""
    if err.retry_after_s is not None:
        if err.retry_after_s > max_retry_after_s:
            raise err
        return err.retry_after_s + random.uniform(0, 0.5)
    return backoff_delay(attempt)


class ResilientLLM:
    def __init__(
        self,
        inner: LLMProvider,
        *,
        structured_timeout_s: float = 20.0,
        first_token_timeout_s: float = 8.0,
        idle_timeout_s: float = 8.0,
        retries: int = 2,
        max_retry_after_s: float = 10.0,
    ) -> None:
        self.inner = inner
        self.name = inner.name
        self.structured_timeout_s = structured_timeout_s
        self.first_token_timeout_s = first_token_timeout_s
        self.idle_timeout_s = idle_timeout_s
        self.retries = retries
        self.max_retry_after_s = max_retry_after_s

    async def structured(
        self, messages: list[Message], schema: type[T], *, temperature: float = 0.2
    ) -> T:
        return await with_retries(
            lambda: self.inner.structured(messages, schema, temperature=temperature),
            provider=self.name,
            operation=f"structured:{schema.__name__}",
            timeout_s=self.structured_timeout_s,
            retries=self.retries,
            max_retry_after_s=self.max_retry_after_s,
        )

    async def agent_step(
        self,
        system: str,
        history: list[AgentEntry],
        tools: list[ToolSpec],
        *,
        temperature: float = 0.3,
    ) -> AgentTurn:
        """One agent turn has no side effects (tools run in our loop), so it's safe to retry."""
        return await with_retries(
            lambda: self.inner.agent_step(system, history, tools, temperature=temperature),
            provider=self.name,
            operation="agent_step",
            timeout_s=self.structured_timeout_s,
            retries=self.retries,
            max_retry_after_s=self.max_retry_after_s,
        )

    async def stream_text(
        self, messages: list[Message], *, temperature: float = 0.7, max_tokens: int = 300
    ) -> AsyncIterator[str]:
        for attempt in range(self.retries + 1):
            start = time.perf_counter()
            stream = self.inner.stream_text(
                messages, temperature=temperature, max_tokens=max_tokens
            )
            yielded = False
            try:
                while True:
                    timeout = self.idle_timeout_s if yielded else self.first_token_timeout_s
                    try:
                        chunk = await asyncio.wait_for(anext(stream), timeout)
                    except StopAsyncIteration:
                        break
                    if not yielded:
                        PROVIDER_LATENCY.labels(self.name, "stream_ttft").observe(
                            time.perf_counter() - start
                        )
                        yielded = True
                    yield chunk
                PROVIDER_LATENCY.labels(self.name, "stream_total").observe(
                    time.perf_counter() - start
                )
                return
            except (TimeoutError, ProviderError) as exc:
                PROVIDER_ERRORS.labels(self.name, "stream").inc()
                # A timeout means the service is slow, and a retry restarts the same wait
                # (measured: 3 attempts x 8 s = 24 s of silence). Only fast failures are retried.
                retryable = isinstance(exc, ProviderError) and exc.retryable
                if yielded or not retryable or attempt == self.retries:
                    if isinstance(exc, ProviderError):
                        raise
                    raise ProviderError(self.name, "stream timed out", retryable=True) from exc
                if isinstance(exc, ProviderError):
                    await asyncio.sleep(_wait_s(exc, attempt, self.max_retry_after_s))
                else:
                    await asyncio.sleep(backoff_delay(attempt))
            finally:
                await _aclose(stream)


async def _aclose(stream: AsyncIterator[str]) -> None:
    """Close the inner generator so a cancelled stream releases its HTTP connection."""
    aclose = getattr(stream, "aclose", None)
    if aclose is not None:
        await aclose()
