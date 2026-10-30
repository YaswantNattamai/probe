"""Deterministic speech providers for tests and offline development.

FakeSTT ignores the audio content: each end of utterance (b"") produces the next queued
transcript, and partials are prefixes of that transcript, emitted as audio arrives. Queue
an Exception to simulate an STT failure.
FakeTTS returns silence whose length depends on the text, so playback timing is realistic.
"""

import asyncio
from collections import deque
from collections.abc import AsyncIterator
from typing import Any

from app.providers.base import TranscriptEvent

PARTIAL_EVERY_FRAMES = 25  # ~0.5 s of 20 ms frames


class FakeSTT:
    name = "fake-stt"

    def __init__(self) -> None:
        self.script: deque[Any] = deque()
        self.default = "I built it because students needed it, and I chose WebSockets."
        self.vocabulary: list[str] | None = None

    def queue(self, *texts: Any) -> None:
        self.script.extend(texts)

    async def stream(
        self, audio: AsyncIterator[bytes], vocabulary: list[str] | None = None
    ) -> AsyncIterator[TranscriptEvent]:
        self.vocabulary = vocabulary
        frames = 0
        async for chunk in audio:
            nxt = self.script[0] if self.script else self.default
            if chunk == b"":
                item = self.script.popleft() if self.script else self.default
                if isinstance(item, Exception):
                    raise item
                frames = 0
                yield TranscriptEvent(str(item), is_final=True)
                continue
            frames += 1
            if frames % PARTIAL_EVERY_FRAMES == 0 and isinstance(nxt, str):
                words = nxt.split()
                yield TranscriptEvent(" ".join(words[: frames // PARTIAL_EVERY_FRAMES]), False)


class FakeTTS:
    name = "fake-tts"
    sample_rate = 16_000

    def __init__(self) -> None:
        self.fail_next: Exception | None = None
        self.spoken: list[str] = []

    async def stream(self, text: str, voice: str = "default") -> AsyncIterator[bytes]:
        if self.fail_next is not None:
            exc, self.fail_next = self.fail_next, None
            raise exc
        self.spoken.append(text)
        seconds = 0.06 * len(text.split()) + 0.1
        total = int(seconds * self.sample_rate) * 2
        step = self.sample_rate * 2 // 10  # 100 ms
        for i in range(0, total, step):
            await asyncio.sleep(0)
            yield bytes(min(step, total - i))
