"""Voice mode end to end over a real WebSocket, with fake STT/TTS and synthetic microphone audio.

The VAD and endpointer count audio frames, not wall-clock time, so audio can be streamed
faster than real time and the tests stay fast and deterministic.
"""

import asyncio
import uuid
from collections.abc import AsyncIterator

import numpy as np
import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.db import SessionLocal
from app.models import Turn, TurnLatency
from app.providers.base import ProviderError
from app.providers.fake_llm import FakeLLM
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


async def speak(ws: WS, audio: bytes, realtime: bool = False) -> None:
    """Send 20 ms frames. The VAD counts frames, so pacing is only needed when a test needs
    partial captions to arrive while the candidate is still talking, as with a real mic."""
    import asyncio

    for i in range(0, len(audio), FRAME):
        await ws.conn.send(audio[i : i + FRAME])
        if realtime:
            await asyncio.sleep(0.02)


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
    await speak(ws, tone(1.2), realtime=True)
    await speak(ws, silence(1.0))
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
    # Latency telemetry is written just after the reply is delivered (best effort, not part
    # of the speaking.end guarantee), so allow it a moment.
    lat = None
    for _ in range(40):
        async with SessionLocal() as db:
            lat = await db.scalar(select(TurnLatency).where(TurnLatency.turn_id == cand.id))
        if lat is not None:
            break
        await asyncio.sleep(0.05)
    assert lat is not None
    assert lat.endpoint_ms is not None and lat.endpoint_ms >= 0
    assert lat.stt_final_ms is not None and lat.engine_ms is not None
    assert lat.total_ms is not None and lat.total_ms >= lat.engine_ms


async def interviewer_turns(sid: str) -> list[Turn]:
    async with SessionLocal() as db:
        rows = await db.scalars(
            select(Turn)
            .where(Turn.session_id == uuid.UUID(sid), Turn.speaker == "interviewer")
            .order_by(Turn.idx)
        )
        return list(rows)


async def test_short_noise_during_playback_does_not_interrupt(
    voice: tuple[str, WS, list[dict[str, object]]],
) -> None:
    sid, ws, _ = voice  # playback.finished NOT sent: the interviewer is still speaking
    await speak(ws, tone(0.15) + silence(1.0))  # a cough: shorter than the 250 ms threshold
    await ws.send({"type": "ping"})
    events = await ws.until("pong")
    assert not any(e["type"] == "interviewer.interrupted" for e in events)
    turns = await interviewer_turns(sid)
    assert len(turns) == 1 and not turns[0].interrupted


async def test_barge_in_during_playback_records_what_was_heard(
    voice: tuple[str, WS, list[dict[str, object]]], fake_speech: tuple[FakeSTT, FakeTTS]
) -> None:
    import asyncio

    sid, ws, opening = voice
    stt, _ = fake_speech
    stt.queue("Sorry to cut in, I built SketchGuess because clubs needed online game nights.")
    full = said(opening)[0]
    await asyncio.sleep(0.6)  # part of the opening has "played"
    await speak(ws, tone(1.2) + silence(1.0))
    events = await ws.until("interviewer.speaking.end")
    interrupted = next(e for e in events if e["type"] == "interviewer.interrupted")
    assert interrupted["utterance_id"] == opening[2]["utterance_id"]
    heard = str(interrupted["heard"])
    assert len(heard) < len(full)
    assert all(w in full for w in heard.rstrip(".").split())
    # The new speech became a normal answer, and the record keeps only what was heard.
    assert any(e["type"] == "transcript.final" for e in events)
    turns = await interviewer_turns(sid)
    assert turns[0].interrupted and turns[0].text == heard
    assert len(turns) == 2 and not turns[1].interrupted


async def test_barge_in_while_generating_cancels_llm_and_tts(
    voice: tuple[str, WS, list[dict[str, object]]],
    fake_speech: tuple[FakeSTT, FakeTTS],
    fake_llm: FakeLLM,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sid, ws, opening = voice
    stt, _ = fake_speech
    stt.queue(ANSWER, "Let me add one more thing about the design.")
    await finish_playback(ws, opening)
    monkeypatch.setattr(fake_llm, "token_delay_s", 0.15)  # the reply streams slowly
    await speak(ws, tone(1.2) + silence(1.0))
    await ws.until("interviewer.text")  # first sentence of the reply is out; more is coming
    await speak(ws, tone(1.2) + silence(1.0))  # talk over it
    events = await ws.until("interviewer.interrupted")
    reply_id = events[-1]["utterance_id"]
    after = await ws.until("transcript.final")
    assert not any(
        e["type"] == "interviewer.speaking.end" and e["utterance_id"] == reply_id for e in after
    ), "a cancelled utterance must not be announced as finished"
    await ws.until("interviewer.speaking.end")  # the reply to the new answer
    turns = await interviewer_turns(sid)
    cut = next(t for t in turns if t.idempotency_key == f"i-{reply_id}")
    assert cut.interrupted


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


async def test_voice_answers_record_speech_time_and_report_has_pace(
    voice: tuple[str, WS, list[dict[str, object]]],
    fake_speech: tuple[FakeSTT, FakeTTS],
    user_client: AsyncClient,
) -> None:
    from tests.helpers import run_jobs

    sid, ws, opening = voice
    stt, _ = fake_speech
    stt.queue(ANSWER, "Short second answer about the design choices I made.")
    await finish_playback(ws, opening)
    await speak(ws, tone(1.2) + silence(1.0))
    reply = await ws.until("interviewer.speaking.end")
    await finish_playback(ws, reply)
    # A long think before answering. (Frames are sent faster than real time here, so the
    # 250 ms speech-confirmation offset is subtracted without having elapsed: wait 3.5 s.)
    await asyncio.sleep(3.5)
    await speak(ws, tone(1.0) + silence(1.0))
    await ws.until("interviewer.speaking.end")

    async with SessionLocal() as db:
        answers = list(
            await db.scalars(
                select(Turn)
                .where(Turn.session_id == uuid.UUID(sid), Turn.speaker == "candidate")
                .order_by(Turn.idx)
            )
        )
    assert [a.text for a in answers] == [
        ANSWER,
        "Short second answer about the design choices I made.",
    ]
    first, second = answers[0].speech, answers[1].speech
    assert first is not None and second is not None
    assert abs(first["speech_s"] - 1.2) < 0.15 and abs(second["speech_s"] - 1.0) < 0.15
    assert second["response_delay_s"] > 3.0 > first["response_delay_s"]

    await ws.send({"type": "session.end"})
    await ws.until("session.ended")
    await run_jobs()
    metrics = (await user_client.get(f"/sessions/{sid}/report")).json()["metrics"]
    assert metrics["avg_wpm"] is not None and metrics["avg_wpm"] > 100
    assert metrics["long_pauses"] == 1
