"""WebSocket gateway: /ws/interview/{session_id}?token=<ws token>

Per connection, four tasks cooperate through queues:
  receive_loop - reads frames, validates them, answers pings, forwards events to `inbox`
  engine_loop  - the ONLY task that changes interview state; processes `inbox` events one
                 at a time under the per-session Redis lock
  timer_loop   - sends session.timer every few seconds and raises `time_up`
  send_loop    - the only writer to the socket (drains `outbox`)
When any task finishes (disconnect, end, error), the others are cancelled and the session
is auto-paused so the clock doesn't run while the candidate is away.

Voice mode (M3) adds STT/LLM/TTS tasks to this pipeline.
"""

import asyncio
import contextlib
import json
import logging
import time
import uuid
from typing import Any

import jwt
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import ValidationError
from sqlalchemy import select

from app.db import SessionLocal
from app.engine.interview import (
    InterviewEngine,
    InterviewerLine,
    InterviewState,
    load_state,
    save_state,
)
from app.models import InterviewSession, Turn
from app.providers.base import ProviderError
from app.providers.registry import get_llm
from app.security import decode_token
from app.services.locks import redis_lock
from app.services.reports import request_report
from app.ws import protocol as p

router = APIRouter()
log = logging.getLogger(__name__)

HEARTBEAT_TIMEOUT_S = 45.0  # the client pings every 15 s
TIMER_INTERVAL_S = 5.0
_CLOSE = object()
_BACKGROUND: set[asyncio.Task[None]] = set()

# Close codes (4000-4999 are application-defined).
CLOSE_UNAUTHORIZED = 4401
CLOSE_NOT_FOUND = 4404
CLOSE_CONFLICT = 4409
CLOSE_HEARTBEAT = 4408
CLOSE_PROTOCOL = 4400


@router.websocket("/ws/interview/{session_id}")
async def interview_ws(ws: WebSocket, session_id: str, token: str = "") -> None:
    await ws.accept()
    try:
        claims = decode_token(token, "ws")
        sid = uuid.UUID(session_id)
    except (jwt.InvalidTokenError, ValueError):
        await _reject(ws, CLOSE_UNAUTHORIZED, "unauthorized", "Invalid or expired token")
        return
    if claims.get("sid") != session_id:
        await _reject(ws, CLOSE_UNAUTHORIZED, "unauthorized", "Token is for another session")
        return
    async with SessionLocal() as db:
        session = await db.get(InterviewSession, sid)
    # Someone else's session is reported exactly like a missing one.
    if session is None or str(session.user_id) != claims["sub"]:
        await _reject(ws, CLOSE_NOT_FOUND, "not_found", "Session not found")
        return
    if session.status not in ("ready", "active"):
        await _reject(ws, CLOSE_CONFLICT, "session_not_open", f"Session is {session.status}")
        return
    if await load_state(session_id) is None:
        await _reject(ws, CLOSE_CONFLICT, "session_expired", "Session state has expired")
        return
    await InterviewConnection(ws, session_id).run()


async def _reject(ws: WebSocket, code: int, err: str, message: str) -> None:
    await ws.send_json(p.out_error(err, message, recoverable=False))
    await ws.close(code)


class InterviewConnection:
    def __init__(self, ws: WebSocket, session_id: str) -> None:
        self.ws = ws
        self.session_id = session_id
        self.engine = InterviewEngine(get_llm(), SessionLocal)
        self.outbox: asyncio.Queue[Any] = asyncio.Queue()
        self.inbox: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        self.started = False
        self.time_up_sent = False

    async def run(self) -> None:
        tasks = [
            asyncio.create_task(self.receive_loop(), name="receive_loop"),
            asyncio.create_task(self.engine_loop(), name="engine_loop"),
            asyncio.create_task(self.timer_loop(), name="timer_loop"),
            asyncio.create_task(self.send_loop(), name="send_loop"),
        ]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in done:
                if not t.cancelled() and t.exception() is not None:
                    log.error("ws task failed", exc_info=t.exception())
        finally:
            # The server may cancel this handler when the client disconnects. Cleanup runs as
            # its own task, shielded, so a cancellation can't skip the auto-pause.
            cleanup = asyncio.create_task(self._shutdown(tasks))
            _BACKGROUND.add(cleanup)  # strong ref: the loop only keeps weak refs to tasks
            cleanup.add_done_callback(_BACKGROUND.discard)
            await asyncio.shield(cleanup)

    async def _shutdown(self, tasks: list[asyncio.Task[None]]) -> None:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await self._on_disconnect()

    def send(self, msg: dict[str, Any]) -> None:
        self.outbox.put_nowait(msg)

    async def close_after_flush(self, code: int) -> None:
        """Ask send_loop to close once everything queued has been sent, then wait to be
        cancelled. Returning here would let run() cancel send_loop before it flushes."""
        self.outbox.put_nowait((_CLOSE, code))
        await asyncio.Event().wait()

    # --- loops ---------------------------------------------------------------------------

    async def receive_loop(self) -> None:
        while True:
            try:
                frame = await asyncio.wait_for(self.ws.receive(), HEARTBEAT_TIMEOUT_S)
            except TimeoutError:
                self.send(p.out_error("heartbeat_timeout", "Connection timed out", False))
                await self.close_after_flush(CLOSE_HEARTBEAT)
            if frame["type"] == "websocket.disconnect":
                return
            if frame.get("bytes") is not None:
                self.send(p.out_error("unsupported", "Audio frames require voice mode", True))
                continue
            raw = frame.get("text") or ""
            if len(raw.encode()) > p.MAX_JSON_FRAME_BYTES:
                self.send(p.out_error("frame_too_large", "Message too large", True))
                continue
            try:
                msg = p.client_message.validate_python(json.loads(raw))
            except (ValueError, ValidationError):
                self.send(p.out_error("invalid_message", "Malformed or unknown message", True))
                continue
            if isinstance(msg, p.Ping):
                self.send({"type": "pong"})
            elif isinstance(msg, p.SessionStart):
                if msg.protocol_version != p.PROTOCOL_VERSION:
                    self.send(p.out_error("protocol_version", "Unsupported protocol", False))
                    await self.close_after_flush(CLOSE_PROTOCOL)
                await self.inbox.put(("start", msg))
            elif isinstance(msg, p.UserText):
                await self.inbox.put(("answer", (msg.text, msg.client_turn_id, time.time())))
            else:
                await self.inbox.put((msg.type.removeprefix("session."), msg))

    async def engine_loop(self) -> None:
        while True:
            kind, payload = await self.inbox.get()
            async with redis_lock(f"session:{self.session_id}", ttl_ms=120_000):
                state = await load_state(self.session_id)
                if state is None:
                    self.send(p.out_error("session_expired", "Session state has expired", False))
                    break
                try:
                    finished = await self._handle(kind, payload, state)
                finally:
                    await save_state(state)
            if finished:
                await self.close_after_flush(1000)
        await self.close_after_flush(CLOSE_CONFLICT)

    async def timer_loop(self) -> None:
        while True:
            await asyncio.sleep(TIMER_INTERVAL_S)
            state = await load_state(self.session_id)
            if state is None or state.status not in ("active", "paused"):
                continue
            now = time.time()
            self.send(p.out_timer(state.remaining_s(now), state.elapsed_s(now)))
            if state.status == "active" and state.remaining_s(now) <= 0 and not self.time_up_sent:
                self.time_up_sent = True
                await self.inbox.put(("time_up", None))

    async def send_loop(self) -> None:
        while True:
            msg = await self.outbox.get()
            if isinstance(msg, tuple) and msg[0] is _CLOSE:
                with contextlib.suppress(RuntimeError, WebSocketDisconnect):
                    await self.ws.close(msg[1])
                return
            await self.ws.send_json(msg)

    # --- event handling (engine_loop only) ----------------------------------------------------

    async def _handle(self, kind: str, payload: Any, state: InterviewState) -> bool:
        """Apply one event. Returns True when the session has ended."""
        if kind == "start":
            return await self._start(state)
        if not self.started:
            self.send(p.out_error("not_started", "Send session.start first", True))
            return False
        if kind == "answer":
            if state.status == "paused":
                self.send(p.out_error("session_paused", "Resume the session to answer", True))
                return False
            text, key, started_at = payload
            self.send(p.out_transcript_final(text, key))
            return await self._process_answer(state, text, key, started_at)
        if kind == "pause":
            self.engine.pause(state, "user")
            self.send(p.out_status("paused"))
        elif kind == "resume":
            return await self._resume(state)
        elif kind == "end":
            await self.engine.end(state)
            await self._ended("candidate_ended")
            return True
        elif kind == "time_up":
            line = await self.engine.time_up(state)
            if line is not None:
                self._emit(line)
                await self._ended("time_up")
                return True
        return False

    async def _start(self, state: InterviewState) -> bool:
        first_connect = state.status == "ready"
        self.started = True
        now = time.time()
        if state.status == "paused" and state.pause_reason == "disconnect":
            self.engine.resume(state)
        self.send(
            p.out_ready(
                state.status, state.remaining_s(now), state.duration_s, await self._transcript()
            )
        )
        if first_connect:
            self.send(p.out_thinking())
            self._emit(await self.engine.start(state))
        return False

    async def _resume(self, state: InterviewState) -> bool:
        self.engine.resume(state)
        self.send(p.out_status("resumed"))
        if state.pending_answer is not None:
            text, key, started_at = state.pending_answer
            state.pending_answer = None
            return await self._process_answer(state, text, key, started_at)
        return False

    async def _process_answer(
        self, state: InterviewState, text: str, key: str, started_at: float
    ) -> bool:
        self.send(p.out_thinking())
        try:
            line = await self.engine.answer(state, text, key, started_at)
        except ProviderError as exc:
            # The LLM wrapper has already retried. Pause rather than hang or lose the answer.
            log.warning(
                "llm failure during answer", extra={"session_id": self.session_id, "err": str(exc)}
            )
            state.pending_answer = (text, key, started_at)
            self.engine.pause(state, "error")
            self.send(
                p.out_error(
                    "llm_unavailable",
                    "The AI interviewer is temporarily unavailable. The session is paused; "
                    "resume to try again. Your answer was saved.",
                    recoverable=True,
                )
            )
            self.send(p.out_status("paused"))
            return False
        if line is None:
            return False  # duplicate delivery of an already-processed answer
        self._emit(line)
        if line.ended:
            await self._ended("completed")
        return line.ended

    async def _ended(self, reason: str) -> None:
        """Every ending requests the feedback report, so the client can follow its progress."""
        async with SessionLocal() as db:
            session = await db.get(InterviewSession, uuid.UUID(self.session_id))
            assert session is not None
            report = await request_report(db, session)
        self.send(p.out_ended(reason, str(report.id)))

    def _emit(self, line: InterviewerLine) -> None:
        self.send(p.out_speaking_start(line.utterance_id))
        self.send(p.out_interviewer_text(line.utterance_id, line.text))
        self.send(p.out_speaking_end(line.utterance_id))

    async def _transcript(self) -> list[dict[str, Any]]:
        async with SessionLocal() as db:
            turns = await db.scalars(
                select(Turn).where(Turn.session_id == uuid.UUID(self.session_id)).order_by(Turn.idx)
            )
            return [{"idx": t.idx, "speaker": t.speaker, "text": t.text} for t in turns]

    async def _on_disconnect(self) -> None:
        """Auto-pause an active session so the clock stops while the candidate is away."""
        with contextlib.suppress(Exception):
            async with redis_lock(f"session:{self.session_id}", wait_s=5):
                state = await load_state(self.session_id)
                if state is not None and state.status == "active":
                    self.engine.pause(state, "disconnect")
                    await save_state(state)
