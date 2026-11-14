"""WebSocket gateway: /ws/interview/{session_id}?token=<ws token>

Per connection, cooperating tasks connected by queues:
  receive_loop - reads frames, validates JSON, answers pings, feeds mic audio to the voice
                 input, forwards events to `inbox`
  engine_loop  - the ONLY task that changes interview state; processes `inbox` events one
                 at a time under the per-session Redis lock
  timer_loop   - sends session.timer every few seconds and raises `time_up`
  send_loop    - the only writer to the socket (drains `outbox`, drops stale partials)
  voice_task   - voice mode only: streaming STT -> final answers into `inbox` (ws/voice.py)
Each interviewer utterance is delivered by two more tasks, `llm_task` (sentences from the
LLM) and `tts_task` (captions + audio), linked by a queue so sentence N is synthesised while
the LLM writes sentence N+1. Both are cancellable (barge-in, M4).

When any connection task finishes (disconnect, end, error), the others are cancelled and
the session is auto-paused so the clock doesn't run while the candidate is away.
"""

import asyncio
import contextlib
import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

import jwt
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import ValidationError
from sqlalchemy import select

from app.db import SessionLocal
from app.engine.cs_bank import concept_terms
from app.engine.interview import (
    InterviewEngine,
    InterviewerLine,
    InterviewState,
    Utterance,
    load_state,
    save_state,
)
from app.metrics import SESSIONS_COMPLETED, WS_CONNECTIONS
from app.models import CandidateProfile, InterviewPlanRow, InterviewSession, Turn
from app.providers.base import ProviderError, TTSProvider
from app.providers.registry import get_live_llm, get_tts
from app.redis_client import redis
from app.schemas.ai import CandidateProfile as ProfileSchema
from app.schemas.ai import InterviewPlan
from app.security import decode_token
from app.services.limits import tokens_left_today
from app.services.locks import redis_lock
from app.services.reports import request_report
from app.voice.latency import TurnTiming, record_latency
from app.ws import protocol as p
from app.ws.voice import VoiceInput, new_turn_id

router = APIRouter()
log = logging.getLogger(__name__)

HEARTBEAT_TIMEOUT_S = 45.0  # the client pings every 15 s
TIMER_INTERVAL_S = 5.0
MAX_QUEUED_PARTIALS = 20  # backpressure: beyond this many queued messages, partials are dropped
_CLOSE = object()
_BACKGROUND: set[asyncio.Task[Any]] = set()  # strong refs to fire-and-forget tasks
# Live connections in this process: used for the task-leak check and graceful shutdown.
ACTIVE_CONNECTIONS: set["InterviewConnection"] = set()

# Close codes (4000-4999 are application-defined).
CLOSE_UNAUTHORIZED = 4401
CLOSE_NOT_FOUND = 4404
CLOSE_CONFLICT = 4409
CLOSE_HEARTBEAT = 4408
CLOSE_PROTOCOL = 4400
CLOSE_TAKEN_OVER = 4410  # another connection now drives this session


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


# The client delays playback start by ~120 ms to absorb jitter (frontend/src/lib/audio.ts).
CLIENT_JITTER_S = 0.12


@dataclass
class Delivery:
    """One interviewer utterance on its way to the candidate, and how far playback got."""

    utterance_id: str
    sentences: list[tuple[str, float]] = field(default_factory=list)  # (text, audio seconds)
    first_audio_at: float | None = None  # monotonic time the first audio chunk was sent
    tasks: list[asyncio.Task[None]] = field(default_factory=list)
    done: bool = False  # generation finished and persisted
    interrupted_at: float | None = None

    @property
    def full_text(self) -> str:
        return " ".join(text for text, _ in self.sentences)

    @property
    def audio_seconds(self) -> float:
        return sum(d for _, d in self.sentences)

    def heard(self, at: float) -> str:
        """What had been played by `at`: whole sentences, then a proportional share of the
        sentence that was cut off (speech duration is close to linear in words)."""
        if self.first_audio_at is None:
            return ""
        elapsed = at - self.first_audio_at - CLIENT_JITTER_S
        heard: list[str] = []
        for text, seconds in self.sentences:
            if elapsed >= seconds:
                heard.append(text)
                elapsed -= seconds
                continue
            words = text.split()
            n = int(len(words) * max(0.0, elapsed) / seconds) if seconds > 0 else 0
            if n:
                heard.append(" ".join(words[:n]) + "...")
            break
        return " ".join(heard)


@dataclass(frozen=True)
class AnswerIn:
    text: str
    key: str  # idempotency key
    started_at: float  # wall clock, for the stored turn
    timing: TurnTiming
    speech: dict[str, float] | None = None  # voice: speaking time, delay before answering


class InterviewConnection:
    def __init__(self, ws: WebSocket, session_id: str) -> None:
        self.ws = ws
        self.session_id = session_id
        self.engine = InterviewEngine(get_live_llm(), SessionLocal)
        self.outbox: asyncio.Queue[Any] = asyncio.Queue()
        self.inbox: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        self.started = False
        self.time_up_sent = False
        self.mode = "text"
        self.voice: VoiceInput | None = None
        self.tts: TTSProvider | None = None
        self.delivery: Delivery | None = None
        self.conn_id = uuid.uuid4().hex
        self.tasks: list[asyncio.Task[None]] = []

    async def run(self) -> None:
        ACTIVE_CONNECTIONS.add(self)
        WS_CONNECTIONS.inc()
        self.tasks = [
            asyncio.create_task(self.receive_loop(), name="receive_loop"),
            asyncio.create_task(self.engine_loop(), name="engine_loop"),
            asyncio.create_task(self.timer_loop(), name="timer_loop"),
            asyncio.create_task(self.send_loop(), name="send_loop"),
            asyncio.create_task(self.takeover_loop(), name="takeover_loop"),
        ]
        try:
            done, _ = await asyncio.wait(self.tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in done:
                if not t.cancelled() and t.exception() is not None:
                    log.error("ws task failed", exc_info=t.exception())
        finally:
            # The server may cancel this handler when the client disconnects. Cleanup runs as
            # its own task, shielded, so a cancellation can't skip the auto-pause (D19).
            cleanup = asyncio.create_task(self._shutdown())
            _BACKGROUND.add(cleanup)  # strong ref: the loop only keeps weak refs to tasks
            cleanup.add_done_callback(_BACKGROUND.discard)
            await asyncio.shield(cleanup)

    async def _shutdown(self) -> None:
        for t in self.tasks:
            t.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        try:
            await self._on_disconnect()
        finally:
            ACTIVE_CONNECTIONS.discard(self)
            WS_CONNECTIONS.dec()

    def send(self, msg: dict[str, Any] | bytes) -> None:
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
            audio = frame.get("bytes")
            if audio is not None:
                if self.voice is None:
                    self.send(p.out_error("unsupported", "Audio frames require voice mode", True))
                elif len(audio) > p.MAX_AUDIO_FRAME_BYTES or len(audio) % 2:
                    self.send(p.out_error("bad_audio_frame", "Invalid audio frame", True))
                else:
                    self.voice.on_audio(audio)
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
            elif isinstance(msg, p.PlaybackFinished):
                if self.voice is not None:
                    self.voice.playback_finished(msg.utterance_id)
            elif isinstance(msg, p.SessionStart):
                if msg.protocol_version != p.PROTOCOL_VERSION:
                    self.send(p.out_error("protocol_version", "Unsupported protocol", False))
                    await self.close_after_flush(CLOSE_PROTOCOL)
                await self.inbox.put(("start", msg))
            elif isinstance(msg, p.UserText):
                timing = TurnTiming(mode="text", final=time.perf_counter())
                await self.inbox.put(
                    ("answer", AnswerIn(msg.text, msg.client_turn_id, time.time(), timing))
                )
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
            if isinstance(msg, bytes):
                await self.ws.send_bytes(msg)
                continue
            if msg.pop("_droppable", False) and self.outbox.qsize() > MAX_QUEUED_PARTIALS:
                continue  # backpressure: a newer partial will follow; finals are never dropped
            await self.ws.send_json(msg)

    async def takeover_loop(self) -> None:
        """Exactly one connection drives a session. A new connection (new tab, or a reconnect
        while the old socket is still half-open) announces itself on a Redis channel, so the
        old one closes even if it lives on another server instance."""
        channel = f"probe:session:{self.session_id}:takeover"
        pubsub = redis.pubsub()
        try:
            await pubsub.subscribe(channel)
            await redis.publish(channel, self.conn_id)
            while True:
                msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=30.0)
                if msg is None or msg["data"] == self.conn_id.encode():
                    continue
                self.send(
                    p.out_error(
                        "session_taken_over",
                        "This interview was opened in another window.",
                        recoverable=False,
                    )
                )
                await self.close_after_flush(CLOSE_TAKEN_OVER)
        finally:
            with contextlib.suppress(Exception):
                await asyncio.shield(pubsub.aclose())  # type: ignore[no-untyped-call]

    # --- event handling (engine_loop only) ----------------------------------------------------

    async def _handle(self, kind: str, payload: Any, state: InterviewState) -> bool:
        """Apply one event. Returns True when the session has ended."""
        if kind == "start":
            return await self._start(state, payload)
        if not self.started:
            self.send(p.out_error("not_started", "Send session.start first", True))
            return False
        if kind == "answer":
            if state.status == "paused":
                self.send(p.out_error("session_paused", "Resume the session to answer", True))
                return False
            self.send(p.out_transcript_final(payload.text, payload.key))
            return await self._process_answer(state, payload)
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
            utt = await self.engine.time_up(state)
            if utt is not None:
                await self._deliver(state, utt, None)
                await self._ended("time_up")
                return True
        elif kind == "stt_failed":
            self._switch_to_text(payload)
        elif kind == "interrupted":
            await self.engine.amend_interrupted(state, *payload)
        return False

    async def _start(self, state: InterviewState, msg: p.SessionStart) -> bool:
        first_connect = state.status == "ready"
        self.started = True
        if msg.mode == "voice" and self.voice is None:
            await self._enable_voice()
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
            await self._deliver(state, await self.engine.start(state), None)
        return False

    async def _resume(self, state: InterviewState) -> bool:
        self.engine.resume(state)
        self.send(p.out_status("resumed"))
        if state.pending_answer is not None:
            text, key, started_at = state.pending_answer
            state.pending_answer = None
            timing = TurnTiming(mode=self.mode, final=time.perf_counter())
            return await self._process_answer(state, AnswerIn(text, key, started_at, timing))
        return False

    async def _process_answer(self, state: InterviewState, a: AnswerIn) -> bool:
        if state.user_id and await tokens_left_today(state.user_id) <= 0:
            # Daily AI budget used up: close the interview politely instead of failing.
            self.send(
                p.out_error(
                    "daily_tokens_exceeded",
                    "You've reached today's AI usage limit, so we'll wrap up here.",
                    recoverable=False,
                )
            )
            utt = await self.engine.time_up(state)
            if utt is not None:
                await self._deliver(state, utt, None)
            await self._ended("daily_limit")
            return True
        self.send(p.out_thinking())
        try:
            utt = await self.engine.answer(state, a.text, a.key, a.started_at, a.speech)
        except ProviderError as exc:
            # The LLM wrapper has already retried. Pause rather than hang or lose the answer.
            log.warning(
                "llm failure during answer", extra={"session_id": self.session_id, "err": str(exc)}
            )
            state.pending_answer = (a.text, a.key, a.started_at)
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
        if utt is None:
            return False  # duplicate delivery of an already-processed answer
        a.timing.decided = time.perf_counter()
        line = await self._deliver(state, utt, a.timing)
        if utt.candidate_turn_id is not None:
            # Telemetry must survive the client disconnecting right after the reply (a load
            # test lost a third of its records this way), so it runs shielded (as in D19).
            rec = asyncio.create_task(record_latency(SessionLocal, utt.candidate_turn_id, a.timing))
            _BACKGROUND.add(rec)
            rec.add_done_callback(_BACKGROUND.discard)
            stages = await asyncio.shield(rec)
            log.info("turn latency", extra={"session_id": self.session_id, **stages})
        if line.ended:
            await self._ended("completed")
        return line.ended

    # --- interviewer output --------------------------------------------------------------------

    async def _deliver(
        self, state: InterviewState, utt: Utterance, timing: TurnTiming | None
    ) -> InterviewerLine:
        voice = self.mode == "voice" and self.tts is not None
        uid = utt.utterance_id
        rate = self.tts.sample_rate if voice and self.tts else 16_000
        self.send(p.out_speaking_start(uid, rate if voice else None))
        delivery = Delivery(uid)
        self.delivery = delivery
        if self.voice is not None:
            self.voice.begin_speaking(uid)
        sentences: asyncio.Queue[str | None] = asyncio.Queue()
        started_at = time.time()

        async def llm_task() -> None:
            try:
                async for sentence in self.engine.speak(state, utt):
                    if timing is not None and timing.first_sentence is None:
                        timing.first_sentence = time.perf_counter()
                    await sentences.put(sentence)
            finally:
                await sentences.put(None)

        async def tts_task() -> None:
            seq = 0
            while (sentence := await sentences.get()) is not None:
                self.send(p.out_interviewer_text(uid, sentence))
                audio_bytes = 0
                if voice and self.tts is not None:
                    try:
                        async for pcm in self.tts.stream(sentence):
                            if delivery.first_audio_at is None:
                                delivery.first_audio_at = time.monotonic()
                                if timing is not None:
                                    timing.first_audio = time.perf_counter()
                            self.send(p.audio_frame(uid, seq, pcm))
                            seq += 1
                            audio_bytes += len(pcm)
                    except ProviderError as exc:
                        self._tts_failed(str(exc))
                delivery.sentences.append((sentence, audio_bytes / 2 / rate))
                if timing is not None and timing.first_audio is None:
                    timing.first_audio = time.perf_counter()  # text mode: first caption

        delivery.tasks = [
            asyncio.create_task(llm_task(), name="llm_task"),
            asyncio.create_task(tts_task(), name="tts_task"),
        ]
        try:
            await asyncio.gather(*delivery.tasks)
        except asyncio.CancelledError:
            task = asyncio.current_task()
            if delivery.interrupted_at is None or (task is not None and task.cancelling()):
                raise  # a real cancellation (shutdown), not a barge-in
        if delivery.interrupted_at is not None:
            # Barge-in while still generating: record only what the candidate heard.
            heard = delivery.heard(delivery.interrupted_at)
            return await self.engine.finish_utterance(
                state, utt, heard, started_at, interrupted=True
            )
        delivery.done = True  # from here on, a barge-in amends the persisted turn instead
        # Persist before announcing the end, so "speaking.end" always means "in the record".
        line = await self.engine.finish_utterance(state, utt, delivery.full_text, started_at)
        self.send(p.out_speaking_end(uid))
        if self.voice is not None:
            self.voice.audio_sent(uid, delivery.audio_seconds)
        return line

    def barge_in(self, utterance_id: str, began: float) -> None:
        """Called from receive_loop when the candidate starts talking over the interviewer."""
        d = self.delivery
        if d is None or d.utterance_id != utterance_id or d.interrupted_at is not None:
            return
        d.interrupted_at = began
        heard = d.heard(began)
        self.send(p.out_interrupted(utterance_id, heard))  # client flushes this utterance
        if not d.done:
            for t in d.tasks:
                t.cancel()  # still generating: _deliver persists the heard part
        else:
            self.inbox.put_nowait(("interrupted", (utterance_id, heard)))  # amend the record

    # --- voice mode ----------------------------------------------------------------------------

    async def _enable_voice(self) -> None:
        try:
            self.tts = await asyncio.to_thread(get_tts)  # may load the voice model
        except Exception as exc:  # noqa: BLE001
            log.exception("text-to-speech unavailable")
            self.send(p.out_error("tts_unavailable", "Voice output is unavailable.", True))
            self.send(p.out_mode("text", f"tts: {type(exc).__name__}"))
            return
        self.mode = "voice"
        self.voice = VoiceInput(
            send=self.send,
            submit_answer=self._voice_answer,
            on_failure=self._voice_failed,
            vocabulary=await self._vocabulary(),
            on_barge_in=self.barge_in,
        )
        task = asyncio.create_task(self.voice.run(), name="voice_task")
        self.tasks.append(task)

    async def _voice_answer(
        self, text: str, started_at: float, timing: TurnTiming, speech: dict[str, float]
    ) -> None:
        answer = AnswerIn(text, new_turn_id(), started_at, timing, speech)
        await self.inbox.put(("answer", answer))

    async def _voice_failed(self, reason: str) -> None:
        await self.inbox.put(("stt_failed", reason))

    def _switch_to_text(self, reason: str) -> None:
        """Graceful degradation: keep interviewing, but the candidate types answers."""
        self.voice = None
        self.send(
            p.out_error(
                "stt_unavailable",
                "Speech recognition stopped working. You can keep going by typing your answers.",
                recoverable=True,
            )
        )
        self.send(p.out_mode("text", f"stt: {reason}"))

    def _tts_failed(self, reason: str) -> None:
        """Voice output failed: questions continue as captions only."""
        if self.tts is None:
            return
        self.tts = None
        log.warning("text-to-speech failed", extra={"session_id": self.session_id, "err": reason})
        self.send(
            p.out_error(
                "tts_unavailable", "Voice output stopped. Questions will appear as text.", True
            )
        )

    async def _vocabulary(self) -> list[str]:
        """Terms speech recognition should expect: concept terms of the planned CS questions
        first (only the first ~40 fit in Whisper's prompt), then the candidate's resume terms."""
        async with SessionLocal() as db:
            session = await db.get(InterviewSession, uuid.UUID(self.session_id))
            row = await db.get(CandidateProfile, session.profile_id) if session else None
            plan_row = await db.scalar(
                select(InterviewPlanRow).where(
                    InterviewPlanRow.session_id == uuid.UUID(self.session_id)
                )
            )
        terms: list[str] = []
        if plan_row is not None:
            terms += concept_terms(InterviewPlan.model_validate(plan_row.plan))
        if row is not None:
            prof = ProfileSchema.model_validate(row.data)
            terms += [x.name for x in prof.projects] + [x.organization for x in prof.experience]
            terms += prof.skills + [t for x in prof.projects for t in x.tech_stack]
        return list(dict.fromkeys(t for t in terms if t))

    # --- misc ----------------------------------------------------------------------------------

    async def _ended(self, reason: str) -> None:
        """Every ending requests the feedback report, so the client can follow its progress."""
        async with SessionLocal() as db:
            session = await db.get(InterviewSession, uuid.UUID(self.session_id))
            assert session is not None
            report = await request_report(db, session)
        SESSIONS_COMPLETED.labels(reason).inc()
        self.send(p.out_ended(reason, str(report.id)))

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
