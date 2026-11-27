"""Speech components. Real-model tests run only with PROBE_SPEECH_TESTS=1 (they load Whisper)."""

import os
from collections.abc import AsyncIterator

import numpy as np
import pytest

from app.providers.fake_speech import FakeSTT, FakeTTS
from app.voice.vad import EnergyVAD, FrameSplitter

SR = 16_000


def tone(seconds: float, amp: float = 0.3) -> bytes:
    t = np.arange(int(seconds * SR)) / SR
    return (amp * np.sin(2 * np.pi * 220 * t) * 32767).astype(np.int16).tobytes()


def silence(seconds: float) -> bytes:
    return bytes(int(seconds * SR) * 2)


def test_frame_splitter_reframes_arbitrary_chunks() -> None:
    fs = FrameSplitter(EnergyVAD())
    audio = tone(0.1) + silence(0.1)  # 200 ms = 10 frames of 20 ms
    decisions = []
    for i in range(0, len(audio), 222):  # odd chunk sizes, as sockets deliver them
        decisions += list(fs.push(audio[i : i + 222]))
    assert decisions == [True] * 5 + [False] * 5


async def chunks(*parts: bytes, frame: int = 640, realtime: bool = False) -> AsyncIterator[bytes]:
    """Yield 20 ms frames (640 bytes); with realtime=True, paced like a live microphone."""
    import asyncio

    for p in parts:
        if p == b"":
            yield b""
        for i in range(0, len(p), frame):
            if realtime:
                await asyncio.sleep(len(p[i : i + frame]) / 2 / SR)
            yield p[i : i + frame]


async def test_fake_stt_one_final_per_utterance_with_partials() -> None:
    stt = FakeSTT()
    stt.queue("first answer here today", "second one")
    events = [e async for e in stt.stream(chunks(tone(1.2), b"", tone(0.2), b""))]
    finals = [e.text for e in events if e.is_final]
    partials = [e.text for e in events if not e.is_final]
    assert finals == ["first answer here today", "second one"]
    assert partials and all("first answer here today".startswith(p) for p in partials)


async def test_fake_tts_duration_scales_with_text() -> None:
    tts = FakeTTS()
    short = b"".join([c async for c in tts.stream("Hi.")])
    long = b"".join(
        [c async for c in tts.stream("This is a much longer sentence with many words.")]
    )
    assert len(long) > len(short) > 0


# --- real models (opt-in) ---------------------------------------------------------------

speech = pytest.mark.skipif(
    os.environ.get("PROBE_SPEECH_TESTS") != "1", reason="set PROBE_SPEECH_TESTS=1 to run"
)
SENTENCE = "I chose WebSockets and Redis because every stroke had to appear instantly."


def piper_speech_16k() -> bytes:
    from app.config import get_settings
    from app.providers.piper_tts import load_voice

    voice = load_voice(str(get_settings().tts_voice))
    pcm = b"".join(c.audio_int16_bytes for c in voice.synthesize(SENTENCE))
    x = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
    rate = voice.config.sample_rate
    n = int(len(x) * SR / rate)
    return np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x).astype(np.int16).tobytes()


@speech
def test_silero_separates_speech_from_silence() -> None:
    from app.voice.vad import SileroVAD

    fs = FrameSplitter(SileroVAD())
    on_speech = list(fs.push(piper_speech_16k()))
    on_silence = list(fs.push(silence(1.0)))
    assert sum(on_speech) / len(on_speech) > 0.6
    assert sum(on_silence[5:]) == 0  # allow a short hangover after speech


@speech
async def test_whisper_streams_partials_and_final() -> None:
    from app.config import get_settings
    from app.providers.whisper_stt import WhisperSTT

    s = get_settings()
    stt = WhisperSTT(s.stt_model, s.stt_cpu_model, s.stt_device, s.models_dir / "whisper")
    audio = piper_speech_16k()
    events = [
        e
        async for e in stt.stream(
            chunks(audio, b"", realtime=True), vocabulary=["WebSockets", "Redis"]
        )
    ]
    final = [e for e in events if e.is_final]
    assert len(final) == 1 and any(e for e in events if not e.is_final)
    text = final[0].text.lower()
    assert "websocket" in text.replace(" ", "") and "instantly" in text
    assert "redis" in text  # resume vocabulary is honoured by the final-transcript model


@speech
async def test_piper_streams_chunks_at_voice_rate() -> None:
    from app.config import get_settings
    from app.providers.piper_tts import PiperTTS

    tts = PiperTTS(get_settings().tts_voice)
    parts = [c async for c in tts.stream("Tell me about the trade-offs.")]
    assert len(parts) > 3 and tts.sample_rate == 22050


def test_whisper_falls_back_to_cpu_when_cuda_libraries_are_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The GPU model loads fine without the CUDA libraries and only fails once it is used."""
    import sys
    from types import SimpleNamespace

    from app.providers.whisper_stt import load_model

    class LazyModel:
        def __init__(self, name: str, device: str, **_: object) -> None:
            self.device = device

        def transcribe(self, audio: np.ndarray, **_: object) -> tuple[object, None]:
            def segments():  # type: ignore[no-untyped-def]
                if self.device == "cuda":
                    raise RuntimeError("Library cublas64_12.dll is not found")
                yield from ()

            return segments(), None

    cuda = SimpleNamespace(get_cuda_device_count=lambda: 1)
    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=LazyModel))
    monkeypatch.setitem(sys.modules, "ctranslate2", cuda)
    load = load_model.__wrapped__  # without the cache
    model, label = load("small.en", "base.en", "auto", "models")
    assert (model.device, label) == ("cpu", "base.en@cpu")


def test_heard_text_tracks_playback_position() -> None:
    from app.ws.gateway import CLIENT_JITTER_S, Delivery

    d = Delivery(
        "u" * 32, sentences=[("Thanks for that.", 1.0), ("How many users did you test with?", 2.0)]
    )
    d.first_audio_at = 100.0
    t0 = 100.0 + CLIENT_JITTER_S
    assert d.heard(t0 - 0.05) == ""
    assert d.heard(t0 + 1.0) == "Thanks for that."
    assert d.heard(t0 + 2.0) == "Thanks for that. How many users..."
    assert d.heard(t0 + 10) == d.full_text
    assert Delivery("v" * 32).heard(500.0) == ""  # no audio was ever sent (text mode / TTS down)
