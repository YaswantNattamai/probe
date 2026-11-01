"""Voice mode end to end over a real WebSocket, with fake STT/TTS and synthetic microphone audio.

The VAD and endpointer count audio frames, not wall-clock time, so audio can be streamed
faster than real time and the tests stay fast and deterministic.
"""

import uuid
from collections.abc import AsyncIterator

import numpy as np
import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.db import SessionLocal
from app.models import Turn, TurnLatency
from app.providers.base import ProviderError
from app.providers.fake_speech import FakeSTT, FakeTTS
from app.ws.protocol import AUDIO_HEADER
from tests.conftest import new_session, ready_profile
from tests.wsclient import WS, LiveServer, open_ws, said

SR = 16_000
FRAME = 640  # 20 ms of PCM16
ANSWER = (
    "The problem was that students needed a fun way to practise drawing together. I chose "
    "WebSockets instead of polling because latency mattered."
)


def tone(seconds: float) -> bytes:
    t = np.arange(int(seconds * SR)) / SR
    return (0.3 * np.sin(2 * np.pi * 220 * t) * 32767).astype(np.int16).tobytes()


def silence(seconds: float) -> bytes:
    return bytes(int(seconds * SR) * 2)


async def speak(ws: WS, audio: bytes) -> None:
    for i in range(0, len(audio), FRAME):
        await ws.conn.send(audio[i : i + FRAME])


async def finish_playback(ws: WS, events: list[dict[str, object]]) -> None:
    for e in events:
        if e["type"] == "interviewer.speaking.end":
            await ws.send({"type": "playback.finished", "utterance_id": e["utterance_id"]})


@pytest.fixture
async def voice(
    user_client: AsyncClient, live_server: LiveServer, fake_speech: tuple[FakeSTT, FakeTTS]
) -> AsyncIterator[tuple[str, WS, list[dict[str, object]]]]:
    await ready_profile(user_client)
    sid = str((await new_session(user_client))["id"])
    ws = await open_ws(live_server, user_client, sid)
    await ws.send({"type": "session.start", "protocol_version": 1, "mode": "voice"})
    opening = await ws.until("interviewer.speaking.end")
    yield sid, ws, opening


async def test_opening_is_spoken_with_framed_audio(
    voice: tuple[str, WS, list[dict[str, object]]],
) -> None:
    _, ws, opening = voice
    start = next(e for e in opening if e["type"] == "interviewer.speaking.start")
    assert start["sample_rate"] == 16_000
    assert ws.audio, "no audio frames received"
    seqs = []
    for frame in ws.audio:
        magic, version, _, seq, uid = AUDIO_HEADER.unpack_from(frame)
        assert magic == b"P" and version == 1 and uid.hex() == start["utterance_id"]
        assert (len(frame) - AUDIO_HEADER.size) % 2 == 0
        seqs.append(seq)
    assert seqs == list(range(len(seqs)))
    assert "SketchGuess" in said(opening)[0]


async def test_spoken_answer_becomes_a_turn_with_latency_record(
    voice: tuple[str, WS, list[dict[str, object]]], fake_speech: tuple[FakeSTT, FakeTTS]
) -> None:
    sid, ws, opening = voice
    stt, _ = fake_speech
    stt.queue(ANSWER)
    await finish_playback(ws, opening)
    await speak(ws, tone(1.2) + silence(1.0))
    events = await ws.until("interviewer.speaking.end")
    kinds = [e["type"] for e in events]
    assert "transcript.partial" in kinds
    final = next(e for e in events if e["type"] == "transcript.final")
    assert final["text"] == ANSWER
    assert kinds.index("transcript.final") < kinds.index("interviewer.speaking.start")

    async with SessionLocal() as db:
        cand = await db.scalar(
            select(Turn).where(Turn.session_id == uuid.UUID(sid), Turn.speaker == "candidate")
        )
        assert cand is not None and cand.text == ANSWER
        lat = await db.scalar(select(TurnLatency).where(TurnLatency.turn_id == cand.id))
    assert lat is not None
    assert lat.endpoint_ms is not None and lat.endpoint_ms >= 0
    assert lat.stt_final_ms is not None and lat.engine_ms is not None
    assert lat.total_ms is not None and lat.total_ms >= lat.engine_ms


async def test_mic_audio_during_interviewer_playback_is_not_an_answer(
    voice: tuple[str, WS, list[dict[str, object]]],
) -> None:
    sid, ws, _ = voice  # playback.finished NOT sent: the interviewer is still "speaking"
    await speak(ws, tone(1.0) + silence(1.0))
    await ws.send({"type": "ping"})
    await ws.until("pong")
    async with SessionLocal() as db:
        speakers = list(
            await db.scalars(select(Turn.speaker).where(Turn.session_id == uuid.UUID(sid)))
        )
    assert speakers == ["interviewer"]


async def test_stt_failure_degrades_to_text_mode(
    voice: tuple[str, WS, list[dict[str, object]]], fake_speech: tuple[FakeSTT, FakeTTS]
) -> None:
    _, ws, opening = voice
    stt, _ = fake_speech
    stt.queue(ProviderError("fake-stt", "model crashed", retryable=False))
    await finish_playback(ws, opening)
    await speak(ws, tone(1.0) + silence(1.0))
    events = await ws.until("session.mode")
    err = next(e for e in events if e["type"] == "error")
    assert err["code"] == "stt_unavailable" and err["recoverable"] is True
    assert events[-1]["mode"] == "text"
    events = await ws.answer(ANSWER)  # the interview carries on, typed
    assert said(events)


async def test_tts_failure_keeps_questions_as_captions(
    voice: tuple[str, WS, list[dict[str, object]]], fake_speech: tuple[FakeSTT, FakeTTS]
) -> None:
    _, ws, opening = voice
    stt, tts = fake_speech
    stt.queue(ANSWER)
    tts.fail_next = ProviderError("fake-tts", "voice crashed", retryable=False)
    await finish_playback(ws, opening)
    await speak(ws, tone(1.2) + silence(1.0))
    events = await ws.until("interviewer.speaking.end")
    assert any(e["type"] == "error" and e["code"] == "tts_unavailable" for e in events)
    assert said(events)  # the question still arrives as text


async def test_audio_rejected_outside_voice_mode(
    user_client: AsyncClient, live_server: LiveServer
) -> None:
    await ready_profile(user_client)
    sid = str((await new_session(user_client))["id"])
    ws = await open_ws(live_server, user_client, sid)
    await ws.send({"type": "session.start", "protocol_version": 1})
    await ws.until("interviewer.speaking.end")
    await ws.conn.send(silence(0.02))
    assert (await ws.recv())["code"] == "unsupported"
