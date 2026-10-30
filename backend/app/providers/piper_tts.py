"""Text-to-speech with Piper (verified against piper-tts 1.8.0).

`PiperVoice.synthesize(text)` yields `AudioChunk`s (int16 PCM, voice sample rate). One
sentence takes ~80 ms on CPU (real-time factor ~0.03), so each sentence is synthesised in a
worker thread and streamed to the client in ~100 ms chunks.
"""

import asyncio
import time
from collections.abc import AsyncIterator
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.metrics import PROVIDER_LATENCY
from app.providers.base import ProviderError

CHUNK_MS = 100


@lru_cache
def load_voice(path: str) -> Any:
    from piper import PiperVoice

    if not Path(path).exists():
        raise FileNotFoundError(
            f"Piper voice not found at {path}. Download it with: python -m piper.download_voices "
            "en_US-lessac-medium --download-dir models/piper"
        )
    return PiperVoice.load(path)


class PiperTTS:
    name = "piper"

    def __init__(self, voice_path: Path) -> None:
        self.voice = load_voice(str(voice_path))
        self.sample_rate: int = self.voice.config.sample_rate

    def _synthesize(self, text: str) -> bytes:
        start = time.perf_counter()
        pcm = b"".join(chunk.audio_int16_bytes for chunk in self.voice.synthesize(text))
        PROVIDER_LATENCY.labels(self.name, "synthesize").observe(time.perf_counter() - start)
        return pcm

    async def stream(self, text: str, voice: str = "default") -> AsyncIterator[bytes]:
        try:
            pcm = await asyncio.to_thread(self._synthesize, text)
        except Exception as exc:  # noqa: BLE001
            raise ProviderError(self.name, f"synthesis failed: {exc}", retryable=False) from exc
        step = self.sample_rate * 2 * CHUNK_MS // 1000  # bytes per chunk (int16 mono)
        for i in range(0, len(pcm), step):
            yield pcm[i : i + step]
