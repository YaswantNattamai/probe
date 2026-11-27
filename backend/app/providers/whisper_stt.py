"""Streaming speech-to-text on top of faster-whisper (verified against faster-whisper 1.2.1).

Whisper transcribes complete clips, not streams. Streaming is approximated:
  - two models: finals and commits use the accurate model with the candidate's vocabulary
    (resume terms); captions use the fastest model (distil models ignore prompts),
  - partials: every PARTIAL_EVERY_S of new audio, re-transcribe the *uncommitted tail* of the
    current utterance in a background task (skipped while one is still running, so stale
    partials are dropped instead of queuing up),
  - commits: once the tail exceeds COMMIT_AFTER_S, every segment but the last is frozen
    into `committed` text, so the tail stays short,
  - final: on end of utterance (an empty chunk, b""), transcribe the remaining tail once more
    and return committed + tail. Final latency therefore depends on the tail length
    (<= ~15 s, ~250 ms on an RTX 3050), not on the answer length.

GPU work is serialised with a process-wide lock (one model instance, many sessions).
"""

import asyncio
import logging
import os
import sys
import threading
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

from app.metrics import PROVIDER_LATENCY
from app.providers.base import ProviderError, TranscriptEvent

log = logging.getLogger(__name__)

SAMPLE_RATE = 16_000
PARTIAL_EVERY_S = 0.6
COMMIT_AFTER_S = 15.0
_gpu_lock = threading.Lock()


def register_cuda_dlls() -> None:
    """CUDA runtime DLLs ship in pip wheels (nvidia-cublas-cu12, nvidia-cudnn-cu12).
    On Windows their folders must be registered before CTranslate2 loads them."""
    if sys.platform != "win32":
        return
    try:
        import nvidia
    except ImportError:
        return
    for base in nvidia.__path__:
        for sub in ("cublas", "cudnn"):
            path = Path(base) / sub / "bin"
            if path.is_dir():
                os.add_dll_directory(str(path))
                os.environ["PATH"] = str(path) + os.pathsep + os.environ.get("PATH", "")


@lru_cache
def load_model(name: str, cpu_name: str, device: str, models_dir: str) -> tuple[Any, str]:
    """Load once per process. Falls back to the CPU model if the GPU can't be used."""
    register_cuda_dlls()
    from faster_whisper import WhisperModel

    if device in ("auto", "cuda"):
        try:
            import ctranslate2

            if ctranslate2.get_cuda_device_count() > 0:
                model = WhisperModel(
                    name, device="cuda", compute_type="int8_float16", download_root=models_dir
                )
                # Warm-up: the first call compiles kernels and is several times slower. The
                # segments are lazy, so consume them: missing CUDA libraries only fail here.
                segments, _ = model.transcribe(
                    np.zeros(SAMPLE_RATE, dtype=np.float32), language="en"
                )
                list(segments)
                return model, f"{name}@cuda"
        except Exception as exc:  # noqa: BLE001 - any CUDA problem means: use the CPU
            if device == "cuda":
                raise
            log.warning("GPU speech-to-text unavailable, using CPU", extra={"err": str(exc)})
    model = WhisperModel(cpu_name, device="cpu", compute_type="int8", download_root=models_dir)
    return model, f"{cpu_name}@cpu"


@dataclass
class _Utterance:
    chunks: list[np.ndarray] = field(default_factory=list)
    total: int = 0  # samples received
    committed_text: str = ""
    committed_at: int = 0  # sample offset of the uncommitted tail
    since_partial: int = 0

    def tail(self) -> np.ndarray:
        audio = np.concatenate(self.chunks) if self.chunks else np.zeros(0, dtype=np.float32)
        return audio[self.committed_at :]

    def text_with(self, tail_text: str) -> str:
        return f"{self.committed_text} {tail_text}".strip()


class WhisperSTT:
    name = "whisper"

    def __init__(
        self,
        model_name: str,
        cpu_model: str,
        device: str,
        models_dir: Path,
        partial_model: str | None = None,
    ) -> None:
        self.model, self.label = load_model(model_name, cpu_model, device, str(models_dir))
        # Captions only need to look right; finals must get resume terms right.
        self.partial_model = (
            load_model(partial_model, cpu_model, device, str(models_dir))[0]
            if partial_model and self.label.endswith("@cuda")
            else self.model
        )

    def _transcribe(self, audio: np.ndarray, prompt: str | None, fast: bool = False) -> list[Any]:
        model = self.partial_model if fast else self.model
        with _gpu_lock:
            start = time.perf_counter()
            segments, _ = model.transcribe(
                audio,
                language="en",
                beam_size=1,
                condition_on_previous_text=False,
                vad_filter=False,  # our own VAD already decided this is speech
                initial_prompt=prompt,
            )
            # Whisper invents text ("Thank you.") on near-silence; drop such segments.
            kept = [s for s in segments if not (s.no_speech_prob > 0.6 and s.avg_logprob < -1.0)]
            PROVIDER_LATENCY.labels(self.name, "transcribe").observe(time.perf_counter() - start)
            return kept

    async def _run(self, audio: np.ndarray, prompt: str | None, fast: bool = False) -> list[Any]:
        try:
            return await asyncio.to_thread(self._transcribe, audio, prompt, fast)
        except Exception as exc:  # noqa: BLE001
            raise ProviderError(self.name, f"transcription failed: {exc}", retryable=False) from exc

    async def _partial(self, utt: _Utterance, prompt: str | None) -> TranscriptEvent | None:
        tail = utt.tail()
        if len(tail) < SAMPLE_RATE // 4:
            return None
        committing = len(tail) > COMMIT_AFTER_S * SAMPLE_RATE
        # Committed text becomes part of the final, so commits use the accurate model.
        segments = await self._run(tail, prompt, fast=not committing)
        if committing and len(segments) > 1:
            done = segments[:-1]
            utt.committed_text = utt.text_with(" ".join(s.text.strip() for s in done))
            utt.committed_at += int(segments[-1].start * SAMPLE_RATE)
            return TranscriptEvent(utt.text_with(segments[-1].text.strip()), is_final=False)
        return TranscriptEvent(utt.text_with(" ".join(s.text.strip() for s in segments)), False)

    async def stream(
        self, audio: AsyncIterator[bytes], vocabulary: list[str] | None = None
    ) -> AsyncIterator[TranscriptEvent]:
        prompt = (
            ("Interview answer mentioning " + ", ".join(vocabulary[:40]) + ".")
            if vocabulary
            else None
        )
        utt = _Utterance()
        pending: asyncio.Task[TranscriptEvent | None] | None = None
        try:
            async for chunk in audio:
                if chunk == b"":  # end of utterance
                    if pending is not None:
                        await asyncio.gather(pending, return_exceptions=True)
                        pending = None
                    tail = utt.tail()
                    text = utt.committed_text
                    if len(tail) >= SAMPLE_RATE // 10:
                        segments = await self._run(tail, prompt)
                        text = utt.text_with(" ".join(s.text.strip() for s in segments))
                    yield TranscriptEvent(text.strip(), is_final=True)
                    utt = _Utterance()
                    continue
                samples = np.frombuffer(chunk, dtype=np.int16).astype(np.float32) / 32768.0
                utt.chunks.append(samples)
                utt.total += len(samples)
                utt.since_partial += len(samples)
                if pending is not None and pending.done():
                    event = pending.result()
                    pending = None
                    if event is not None:
                        yield event
                if pending is None and utt.since_partial >= PARTIAL_EVERY_S * SAMPLE_RATE:
                    utt.since_partial = 0
                    pending = asyncio.create_task(self._partial(utt, prompt))
        finally:
            if pending is not None:
                pending.cancel()
