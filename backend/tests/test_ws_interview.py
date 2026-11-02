"""End-to-end text-mode interviews over a real WebSocket (fake LLM)."""

import asyncio
import uuid
from collections.abc import AsyncIterator

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.db import SessionLocal
from app.engine.interview import load_state, save_state
from app.models import InterviewSession, Turn
from app.providers.base import ProviderError
from app.providers.fake_llm import FakeLLM
from app.schemas.ai import AnswerAssessment
from app.security import create_token
from app.ws import gateway
from tests.conftest import make_client, new_session, ready_profile, register
from tests.wsclient import WS, LiveServer, open_ws, open_ws_with_token, said

VAGUE = "It was a nice project and I worked on it."
COMPLETE = (
    "The problem was that students needed a fun way to practise drawing together, and nothing "
    "existed. I chose WebSockets instead of polling because latency mattered for the game. "
    "In the end it reduced round start time to two seconds."
)
START = {"type": "session.start", "protocol_version": 1}


def types(events: list[dict[str, object]]) -> list[object]:
    return [e["type"] for e in events]


async def turns_of(session_id: str) -> list[Turn]:
    async with SessionLocal() as db:
        rows = await db.scalars(
            select(Turn).where(Turn.session_id == uuid.UUID(session_id)).order_by(Turn.idx)
        )
        return list(rows)


@pytest.fixture
async def interview(
    user_client: AsyncClient, live_server: LiveServer
) -> AsyncIterator[tuple[str, WS]]:
    await ready_profile(user_client)
    session = await new_session(user_client)
    ws = await open_ws(live_server, user_client, str(session["id"]))
    await ws.send(START)
    yield str(session["id"]), ws
    await ws.conn.close()


async def test_full_interview_follow_up_next_topic_and_wrap_up(
    interview: tuple[str, WS],
) -> None:
    sid, ws = interview
    opening = await ws.until("interviewer.speaking.end")
    kinds = types(opening)
    assert kinds[:3] == ["session.ready", "interviewer.thinking", "interviewer.speaking.start"]
    assert kinds[-1] == "interviewer.speaking.end"
    assert set(kinds[3:-1]) == {"interviewer.text"}  # one caption per sentence
    assert "SketchGuess" in said(opening)[0]

    follow_up = await ws.answer(VAGUE)
    assert types(follow_up)[:2] == ["transcript.final", "interviewer.thinking"]
    assert "deeper" in said(follow_up)[0]

    next_topic = await ws.answer(COMPLETE)
    assert "LibraryBot" in said(next_topic)[0]

    await ws.send({"type": "user.text", "text": COMPLETE, "client_turn_id": uuid.uuid4().hex})
    final = await ws.until("session.ended")
    assert final[-1]["type"] == "session.ended" and final[-1]["reason"] == "completed"
    assert isinstance(final[-1]["report_id"], str)
    assert await ws.closed_code() == 1000

    turns = await turns_of(sid)
    assert [t.speaker[0] for t in turns] == list("icicici")
    assert [t.action for t in turns if t.speaker == "interviewer"] == [
        "NEXT_TOPIC",
        "FOLLOW_UP",
        "NEXT_TOPIC",
        "WRAP_UP",
    ]
    async with SessionLocal() as db:
        s = await db.get(InterviewSession, uuid.UUID(sid))
        assert s is not None and s.status == "ended" and s.llm_tokens_used > 0


async def test_duplicate_answer_is_processed_once(interview: tuple[str, WS]) -> None:
    sid, ws = interview
    await ws.until("interviewer.speaking.end")
    await ws.answer(VAGUE, turn_id="retry-key-123")
    await ws.send({"type": "user.text", "text": VAGUE, "client_turn_id": "retry-key-123"})
    await ws.send({"type": "ping"})
    assert (await ws.until("pong"))[-1]["type"] == "pong"
    assert len(await turns_of(sid)) == 3  # opening, one answer, one follow-up


async def test_reconnect_resumes_with_transcript(
    interview: tuple[str, WS], user_client: AsyncClient, live_server: LiveServer
) -> None:
    sid, ws = interview
    await ws.until("interviewer.speaking.end")
    await ws.answer(VAGUE)
    await ws.conn.close()

    state = None
    t0 = asyncio.get_running_loop().time()
    for _ in range(200):  # the server notices the disconnect asynchronously
        state = await load_state(sid)
        if state and state.status == "paused":
            break
        await asyncio.sleep(0.05)
    waited = asyncio.get_running_loop().time() - t0
    assert state is not None, "state missing"
    assert state.pause_reason == "disconnect", f"status={state.status} after {waited:.2f}s"

    ws2 = await open_ws(live_server, user_client, sid)
    await ws2.send(START)
    ready = await ws2.recv()
    assert ready["type"] == "session.ready" and ready["status"] == "active"
    assert [t["speaker"] for t in ready["transcript"]] == [
        "interviewer",
        "candidate",
        "interviewer",
    ]
    await ws2.answer(COMPLETE)  # the interview carries on where it left off
    assert len(await turns_of(sid)) == 5


async def test_llm_outage_pauses_and_keeps_the_answer(
    interview: tuple[str, WS], fake_llm: FakeLLM
) -> None:
    sid, ws = interview
    await ws.until("interviewer.speaking.end")
    fake_llm.queue(AnswerAssessment, ProviderError("fake", "503", retryable=True))
    await ws.send({"type": "user.text", "text": COMPLETE, "client_turn_id": uuid.uuid4().hex})
    events = await ws.until("session.paused")
    err = next(e for e in events if e["type"] == "error")
    assert err["code"] == "llm_unavailable" and err["recoverable"] is True
    assert [t.speaker for t in await turns_of(sid)] == ["interviewer"]  # nothing half-saved

    await ws.send({"type": "session.resume"})
    resumed = await ws.until("interviewer.speaking.end")
    assert "session.resumed" in types(resumed)
    assert [t.speaker for t in await turns_of(sid)] == ["interviewer", "candidate", "interviewer"]


async def test_time_up_wraps_up(
    user_client: AsyncClient, live_server: LiveServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(gateway, "TIMER_INTERVAL_S", 0.05)
    await ready_profile(user_client)
    sid = str((await new_session(user_client))["id"])
    ws = await open_ws(live_server, user_client, sid)
    await ws.send(START)
    await ws.until("interviewer.speaking.end")

    state = await load_state(sid)
    assert state is not None and state.started_at is not None
    state.started_at -= 10_000  # pretend the session has run far past its duration
    await save_state(state)

    events = await ws.until("session.ended")
    assert events[-1]["reason"] == "time_up"
    assert "interviewer.text" in types(events)  # a closing line was spoken
    assert (await turns_of(sid))[-1].action == "WRAP_UP"


async def test_invalid_messages_are_recoverable(interview: tuple[str, WS]) -> None:
    _, ws = interview
    await ws.until("interviewer.speaking.end")
    await ws.send("not json")
    assert (await ws.recv())["code"] == "invalid_message"
    await ws.send({"type": "user.text", "text": "", "client_turn_id": "abcdefgh"})
    assert (await ws.recv())["code"] == "invalid_message"
    await ws.send({"type": "ping"})
    assert (await ws.recv())["type"] == "pong"


async def test_rejects_bad_token_and_other_users_session(
    user_client: AsyncClient, live_server: LiveServer
) -> None:
    await ready_profile(user_client)
    sid = str((await new_session(user_client))["id"])

    ws = await open_ws_with_token(live_server, sid, "garbage")
    assert (await ws.recv())["code"] == "unauthorized"
    assert await ws.closed_code() == gateway.CLOSE_UNAUTHORIZED

    async with make_client() as other:
        intruder = await register(other, "b@example.com")
        forged = create_token(uuid.UUID(intruder["id"]), "ws", 60, {"sid": sid})
        ws = await open_ws_with_token(live_server, sid, forged)
        assert (await ws.recv())["code"] == "not_found"
        assert await ws.closed_code() == gateway.CLOSE_NOT_FOUND
        assert (await other.post(f"/sessions/{sid}/ws-token")).status_code == 404


async def test_session_cannot_be_reopened_after_end(
    interview: tuple[str, WS], user_client: AsyncClient
) -> None:
    sid, ws = interview
    await ws.until("interviewer.speaking.end")
    await ws.send({"type": "session.end"})
    assert (await ws.until("session.ended"))[-1]["reason"] == "candidate_ended"
    r = await user_client.post(f"/sessions/{sid}/ws-token")
    assert r.status_code == 409


def test_elapsed_time_excludes_pauses() -> None:
    from app.engine.interview import InterviewState
    from app.schemas.ai import InterviewPlan

    s = InterviewState(
        session_id="x",
        persona="friendly",
        difficulty="medium",
        interview_type="behavioural",
        duration_s=600,
        plan=InterviewPlan(topics=[]),
        started_at=1000.0,
        paused_total_s=100.0,
        paused_at=1400.0,
    )
    assert s.elapsed_s(now=1500.0) == 300.0  # 500 wall - 100 earlier pause - 100 current pause
    assert s.remaining_s(now=1500.0) == 300.0


async def test_second_connection_takes_over_the_session(
    interview: tuple[str, WS], user_client: AsyncClient, live_server: LiveServer
) -> None:
    sid, ws1 = interview
    await ws1.until("interviewer.speaking.end")
    ws2 = await open_ws(live_server, user_client, sid)
    await ws2.send(START)
    ready = await ws2.until("session.ready")
    assert ready[-1]["status"] == "active"
    err = await ws1.until("error")
    assert err[-1]["code"] == "session_taken_over"
    assert await ws1.closed_code() == gateway.CLOSE_TAKEN_OVER
    await ws2.answer(VAGUE)  # the new connection drives the interview
    assert len(await turns_of(sid)) == 3
