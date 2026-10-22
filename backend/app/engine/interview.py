"""The interview state machine: orchestrates assess -> decide -> phrase for each turn.

State lives in Redis (fast, survives reconnects and can be read by any instance); every
turn is also written to Postgres (durable record for reports). The transport (WebSocket,
text or voice) calls start() / answer() / time_up() / end() and renders the result.
"""

import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.engine.assessment import assess_answer
from app.engine.persona import PERSONAS
from app.engine.phrasing import phrase_line
from app.engine.policy import Action, PolicyInput, decide
from app.models import InterviewSession, Turn, TurnAssessment
from app.providers.base import LLMProvider, track_usage
from app.redis_client import redis
from app.schemas.ai import AnswerAssessment, InterviewPlan, PlanTopic

STATE_TTL_S = 6 * 3600
RECENT_TURNS = 6


class InterviewState(BaseModel):
    session_id: str
    persona: str
    difficulty: str
    interview_type: str
    duration_s: int
    plan: InterviewPlan
    status: Literal["ready", "active", "paused", "ended"] = "ready"
    pause_reason: Literal["user", "disconnect", "error", ""] = ""
    # An answer that could not be processed (LLM outage). Retried on resume, never lost.
    pending_answer: tuple[str, str, float] | None = None  # (text, idempotency_key, started_at)
    started_at: float | None = None
    paused_at: float | None = None
    paused_total_s: float = 0.0
    topic_index: int = 0
    topic_started_elapsed_s: float = 0.0  # session-elapsed time when this topic began
    follow_ups_on_topic: int = 0
    clarifications_on_topic: int = 0
    probed: list[str] = Field(default_factory=list)
    next_turn_idx: int = 0
    current_question: str = ""
    recent: list[tuple[str, str]] = Field(default_factory=list)

    @property
    def topic(self) -> PlanTopic:
        return self.plan.topics[min(self.topic_index, len(self.plan.topics) - 1)]

    def elapsed_s(self, now: float) -> float:
        if self.started_at is None:
            return 0.0
        paused_now = (now - self.paused_at) if self.paused_at is not None else 0.0
        return max(0.0, now - self.started_at - self.paused_total_s - paused_now)

    def remaining_s(self, now: float) -> float:
        return max(0.0, self.duration_s - self.elapsed_s(now))

    def topic_elapsed_s(self, now: float) -> float:
        return max(0.0, self.elapsed_s(now) - self.topic_started_elapsed_s)


def _key(session_id: str) -> str:
    return f"probe:session:{session_id}:state"


async def load_state(session_id: str) -> InterviewState | None:
    raw = await redis.get(_key(session_id))
    return InterviewState.model_validate_json(raw) if raw else None


async def save_state(state: InterviewState) -> None:
    await redis.set(_key(state.session_id), state.model_dump_json(), ex=STATE_TTL_S)


@dataclass(frozen=True)
class InterviewerLine:
    utterance_id: str
    turn_idx: int
    text: str
    action: str
    ended: bool


def _ts(epoch: float) -> datetime:
    return datetime.fromtimestamp(epoch, UTC)


class InterviewEngine:
    def __init__(
        self,
        llm: LLMProvider,
        sessions: async_sessionmaker[AsyncSession],
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.llm = llm
        self.sessions = sessions
        self.clock = clock

    # --- public operations (the caller holds the per-session lock) -------------------------

    async def start(self, state: InterviewState) -> InterviewerLine:
        now = self.clock()
        state.status, state.started_at = "active", now
        async with self.sessions() as db:
            await db.execute(
                update(InterviewSession)
                .where(InterviewSession.id == uuid.UUID(state.session_id))
                .values(status="active", started_at=_ts(now))
            )
            await db.commit()
        topic = state.plan.topics[0]
        return await self._speak(state, Action.NEXT_TOPIC, "", topic.opening_question, opening=True)

    async def answer(
        self, state: InterviewState, text: str, idempotency_key: str, started_at: float
    ) -> InterviewerLine | None:
        """Process one final candidate answer. Returns None for a duplicate delivery."""
        if state.status != "active":
            return None
        now = self.clock()
        async with self.sessions() as db:
            dup = await db.scalar(
                select(Turn.id).where(
                    Turn.session_id == uuid.UUID(state.session_id),
                    Turn.idempotency_key == idempotency_key,
                )
            )
            if dup is not None:
                return None  # reconnect retry of an answer that was already processed
        topic = state.topic
        with track_usage() as usage:
            assessment = await assess_answer(self.llm, topic, state.current_question, text)
        await self._save_turn(
            state, "candidate", text, idempotency_key, started_at, now, None, assessment
        )
        state.recent = [*state.recent, ("Candidate", text)][-RECENT_TURNS:]
        decision = decide(
            PolicyInput(
                assessment=assessment,
                topic=topic,
                is_last_topic=state.topic_index >= len(state.plan.topics) - 1,
                difficulty=state.difficulty,
                remaining_s=state.remaining_s(now),
                topic_elapsed_s=state.topic_elapsed_s(now),
                follow_ups_on_topic=state.follow_ups_on_topic,
                clarifications_on_topic=state.clarifications_on_topic,
                already_probed=frozenset(state.probed),
                challenge_claims_first=PERSONAS[state.persona].challenge_claims_first,
            )
        )
        await self._add_tokens(state, usage.total)
        question = topic.opening_question
        if decision.action == Action.NEXT_TOPIC:
            state.topic_index += 1
            state.follow_ups_on_topic = state.clarifications_on_topic = 0
            state.probed = []
            state.topic_started_elapsed_s = state.elapsed_s(now)
            question = state.topic.opening_question
        elif decision.action == Action.FOLLOW_UP:
            state.follow_ups_on_topic += 1
            state.probed.append(decision.focus)
        elif decision.action == Action.CLARIFY:
            state.clarifications_on_topic += 1
            question = state.current_question
        return await self._speak(state, decision.action, decision.focus, question)

    async def time_up(self, state: InterviewState) -> InterviewerLine | None:
        if state.status != "active":
            return None
        return await self._speak(state, Action.WRAP_UP, "", "")

    async def end(self, state: InterviewState) -> None:
        """End without a closing line (candidate pressed 'end')."""
        await self._finish(state)

    def pause(self, state: InterviewState, reason: Literal["user", "disconnect", "error"]) -> None:
        if state.status == "active":
            state.status, state.paused_at, state.pause_reason = "paused", self.clock(), reason

    def resume(self, state: InterviewState) -> None:
        if state.status == "paused" and state.paused_at is not None:
            state.paused_total_s += self.clock() - state.paused_at
            state.status, state.paused_at, state.pause_reason = "active", None, ""

    # --- internals -------------------------------------------------------------------------

    async def _speak(
        self,
        state: InterviewState,
        action: Action,
        focus: str,
        question: str,
        opening: bool = False,
    ) -> InterviewerLine:
        with track_usage() as usage:
            text = await phrase_line(
                self.llm,
                persona=state.persona,
                action="OPEN" if opening else action.value,
                focus=focus,
                topic=state.topic,
                question=question,
                recent=state.recent,
            )
        now = self.clock()
        idx = await self._save_turn(
            state, "interviewer", text, f"i-{uuid.uuid4().hex}", now, now, action.value, None
        )
        await self._add_tokens(state, usage.total)
        state.recent = [*state.recent, ("Interviewer", text)][-RECENT_TURNS:]
        state.current_question = text
        ended = action == Action.WRAP_UP
        if ended:
            await self._finish(state)
        return InterviewerLine(
            utterance_id=uuid.uuid4().hex, turn_idx=idx, text=text, action=action.value, ended=ended
        )

    async def _save_turn(
        self,
        state: InterviewState,
        speaker: str,
        text: str,
        key: str,
        started_at: float,
        ended_at: float,
        action: str | None,
        assessment: AnswerAssessment | None,
    ) -> int:
        idx = state.next_turn_idx
        async with self.sessions() as db:
            turn = Turn(
                session_id=uuid.UUID(state.session_id),
                idx=idx,
                speaker=speaker,
                text=text,
                topic_index=state.topic_index,
                action=action,
                started_at=_ts(started_at),
                ended_at=_ts(ended_at),
                idempotency_key=key,
            )
            db.add(turn)
            await db.flush()
            if assessment is not None:
                db.add(TurnAssessment(turn_id=turn.id, assessment=assessment.model_dump()))
            await db.commit()
        state.next_turn_idx = idx + 1
        return idx

    async def _add_tokens(self, state: InterviewState, tokens: int) -> None:
        if tokens:
            async with self.sessions() as db:
                await db.execute(
                    update(InterviewSession)
                    .where(InterviewSession.id == uuid.UUID(state.session_id))
                    .values(llm_tokens_used=InterviewSession.llm_tokens_used + tokens)
                )
                await db.commit()

    async def _finish(self, state: InterviewState) -> None:
        if state.status == "ended":
            return
        self.resume(state)  # close any open pause interval so elapsed time is final
        state.status = "ended"
        async with self.sessions() as db:
            await db.execute(
                update(InterviewSession)
                .where(InterviewSession.id == uuid.UUID(state.session_id))
                .values(status="ended", ended_at=_ts(self.clock()))
            )
            await db.commit()
