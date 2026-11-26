"""Provider interfaces. Code outside app/providers/ depends only on these types.

Swapping a provider (e.g. OpenAI -> another LLM) means adding a module here and a
branch in app/providers/registry.py, with no other changes.
"""

from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Literal, Protocol, TypeVar

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)


@dataclass(frozen=True)
class Message:
    role: Literal["system", "user", "assistant"]
    content: str


@dataclass(frozen=True)
class TranscriptEvent:
    text: str
    is_final: bool


class ProviderError(Exception):
    """Raised by every provider. `retryable` marks transient failures (timeouts, 429, 5xx)."""

    def __init__(
        self, provider: str, message: str, *, retryable: bool, retry_after_s: float | None = None
    ) -> None:
        super().__init__(f"{provider}: {message}")
        self.provider = provider
        self.retryable = retryable
        self.retry_after_s = retry_after_s  # server-suggested wait (e.g. 429 rate limiting)


# --- Tool calling (the agent loop) -----------------------------------------------------------


@dataclass(frozen=True)
class ToolSpec:
    """A tool the model may call: name, what it does, and a JSON schema for its arguments."""

    name: str
    description: str
    parameters: dict[str, Any]


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    args: dict[str, Any]


@dataclass(frozen=True)
class AgentTurn:
    """One model reply: text and/or tool calls. `raw` is the provider's own message, sent back
    verbatim on the next step (reasoning models need their reasoning returned unchanged)."""

    text: str
    calls: tuple[ToolCall, ...] = ()
    raw: Any = None


@dataclass(frozen=True)
class UserTurn:
    text: str


@dataclass(frozen=True)
class ToolResults:
    """Observations returned to the model: one JSON-able result per call."""

    results: tuple[tuple[ToolCall, dict[str, Any]], ...]


AgentEntry = UserTurn | AgentTurn | ToolResults


class LLMProvider(Protocol):
    name: str

    async def agent_step(
        self,
        system: str,
        history: list[AgentEntry],
        tools: list[ToolSpec],
        *,
        temperature: float = 0.3,
    ) -> AgentTurn: ...

    def stream_text(
        self, messages: list[Message], *, temperature: float = 0.7, max_tokens: int = 300
    ) -> AsyncIterator[str]: ...

    async def structured(
        self, messages: list[Message], schema: type[T], *, temperature: float = 0.2
    ) -> T: ...


class STTProvider(Protocol):
    """`audio` yields 16 kHz mono PCM16 chunks; an empty chunk (b"") marks the end of an
    utterance and must produce exactly one final TranscriptEvent. `vocabulary` (project names,
    skills) biases recognition towards terms from the candidate's resume."""

    name: str

    def stream(
        self, audio: AsyncIterator[bytes], vocabulary: list[str] | None = None
    ) -> AsyncIterator[TranscriptEvent]: ...


class TTSProvider(Protocol):
    """Yields mono PCM16 chunks at `sample_rate` for one sentence of text."""

    name: str
    sample_rate: int

    def stream(self, text: str, voice: str = "default") -> AsyncIterator[bytes]: ...


# --- Token usage accounting -------------------------------------------------------------
# Providers report usage here. Callers wrap a unit of work in `track_usage()` to learn its
# cost without threading counters through every function signature.


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    calls: int = 0

    @property
    def total(self) -> int:
        return self.input_tokens + self.output_tokens


# An immutable tuple per context: tasks inherit their parent's trackers when created, and
# sibling tasks (e.g. two interview sessions) never see each other's usage.
_usage: ContextVar[tuple[Usage, ...]] = ContextVar("probe_llm_usage", default=())


@contextmanager
def track_usage() -> Iterator[Usage]:
    usage = Usage()
    token = _usage.set((*_usage.get(), usage))
    try:
        yield usage
    finally:
        _usage.reset(token)


def record_usage(input_tokens: int, output_tokens: int) -> None:
    for u in _usage.get():
        u.input_tokens += input_tokens
        u.output_tokens += output_tokens
        u.calls += 1
