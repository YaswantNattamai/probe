"""All tables. Every user-owned row is reachable from users.id and cascades on delete."""

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TimestampMixin


def user_fk() -> ForeignKey:
    return ForeignKey("users.id", ondelete="CASCADE")


def session_fk() -> ForeignKey:
    return ForeignKey("interview_sessions.id", ondelete="CASCADE")


class User(IdMixin, TimestampMixin, Base):
    __tablename__ = "users"
    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)


class Resume(IdMixin, TimestampMixin, Base):
    __tablename__ = "resumes"
    user_id: Mapped[uuid.UUID] = mapped_column(user_fk(), index=True, nullable=False)
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    extracted_text: Mapped[str | None] = mapped_column(Text)
    # pending -> processing -> done | failed
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    error: Mapped[str | None] = mapped_column(Text)


class CandidateProfile(IdMixin, TimestampMixin, Base):
    """Versioned profile: every edit inserts a new version, and each interview pins one."""

    __tablename__ = "candidate_profiles"
    __table_args__ = (UniqueConstraint("user_id", "version", name="uq_profile_user_version"),)
    user_id: Mapped[uuid.UUID] = mapped_column(user_fk(), index=True, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    source_resume_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("resumes.id", ondelete="SET NULL")
    )
    # "parsed" (straight from the LLM) or "edited" (user-reviewed)
    origin: Mapped[str] = mapped_column(String(20), nullable=False)


class InterviewSession(IdMixin, TimestampMixin, Base):
    __tablename__ = "interview_sessions"
    __table_args__ = (Index("ix_sessions_user_created", "user_id", "created_at"),)
    user_id: Mapped[uuid.UUID] = mapped_column(user_fk(), nullable=False)
    profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("candidate_profiles.id", ondelete="CASCADE"), nullable=False
    )
    interview_type: Mapped[str] = mapped_column(String(30), nullable=False)
    difficulty: Mapped[str] = mapped_column(String(20), nullable=False)
    persona: Mapped[str] = mapped_column(String(30), nullable=False)
    duration_s: Mapped[int] = mapped_column(Integer, nullable=False)
    # CS fundamentals subjects chosen for cs_fundamentals / mixed rounds (empty = all).
    subjects: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]"
    )
    # planning -> ready -> active -> ended | failed
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="planning")
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    llm_tokens_used: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    llm_input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    llm_output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    error: Mapped[str | None] = mapped_column(Text)


class InterviewPlanRow(IdMixin, TimestampMixin, Base):
    __tablename__ = "interview_plans"
    session_id: Mapped[uuid.UUID] = mapped_column(session_fk(), unique=True, nullable=False)
    plan: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)


class Turn(IdMixin, TimestampMixin, Base):
    __tablename__ = "turns"
    __table_args__ = (
        UniqueConstraint("session_id", "idx", name="uq_turn_session_idx"),
        UniqueConstraint("session_id", "idempotency_key", name="uq_turn_session_idem"),
    )
    session_id: Mapped[uuid.UUID] = mapped_column(session_fk(), index=True, nullable=False)
    idx: Mapped[int] = mapped_column(Integer, nullable=False)
    speaker: Mapped[str] = mapped_column(String(20), nullable=False)  # interviewer | candidate
    text: Mapped[str] = mapped_column(Text, nullable=False)
    topic_index: Mapped[int | None] = mapped_column(Integer)
    action: Mapped[str | None] = mapped_column(String(20))  # interviewer turns: policy action
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ended_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    interrupted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    idempotency_key: Mapped[str] = mapped_column(String(64), nullable=False)
    # Voice answers: {"speech_s": seconds of actual speech, "response_delay_s": silence
    # between the question ending and the answer starting}. NULL for typed answers.
    speech: Mapped[dict[str, Any] | None] = mapped_column(JSONB)


class TurnAssessment(IdMixin, TimestampMixin, Base):
    __tablename__ = "turn_assessments"
    turn_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("turns.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    assessment: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)


class TurnLatency(IdMixin, TimestampMixin, Base):
    """Per-stage timings (ms) from the end of user speech to the first interviewer audio."""

    __tablename__ = "turn_latency"
    turn_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("turns.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    endpoint_ms: Mapped[float | None] = mapped_column(Float)
    stt_final_ms: Mapped[float | None] = mapped_column(Float)
    engine_ms: Mapped[float | None] = mapped_column(Float)
    llm_ttft_ms: Mapped[float | None] = mapped_column(Float)
    tts_first_audio_ms: Mapped[float | None] = mapped_column(Float)
    total_ms: Mapped[float | None] = mapped_column(Float)


class Report(IdMixin, TimestampMixin, Base):
    __tablename__ = "reports"
    session_id: Mapped[uuid.UUID] = mapped_column(session_fk(), unique=True, nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(user_fk(), index=True, nullable=False)
    # pending -> processing -> done | failed
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    scores: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    metrics: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    say_it_better: Mapped[list[Any] | None] = mapped_column(JSONB)
    # CS fundamentals questions: key-point checklist + model answer (None for older reports)
    model_answers: Mapped[list[Any] | None] = mapped_column(JSONB)
    share_token: Mapped[str | None] = mapped_column(String(64), unique=True)
    useful_rating: Mapped[int | None] = mapped_column(Integer)  # 1 useful, 0 not useful
    useful_comment: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)


class PracticeAttempt(IdMixin, TimestampMixin, Base):
    """A re-answer of one interview question from the report, assessed like a live answer."""

    __tablename__ = "practice_attempts"
    __table_args__ = (Index("ix_practice_report_turn", "report_id", "turn_idx"),)
    report_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("reports.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(user_fk(), index=True, nullable=False)
    turn_idx: Mapped[int] = mapped_column(Integer, nullable=False)
    answer: Mapped[str] = mapped_column(Text, nullable=False)
    assessment: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)


class CollabRoom(IdMixin, TimestampMixin, Base):
    """A shared code editor that friends join by invite link to run a mock coding round.

    While active, edits live in Redis (an append-only log of Yjs updates, relayed by pub/sub).
    When the room ends, the log is archived here so the owner can review the final code.
    """

    __tablename__ = "collab_rooms"
    owner_id: Mapped[uuid.UUID] = mapped_column(user_fk(), index=True, nullable=False)
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    host_name: Mapped[str] = mapped_column(String(60), nullable=False)
    invite_token: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    # active -> ended
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    document: Mapped[bytes | None] = mapped_column(LargeBinary)  # archived updates when ended
    # Optional problem text the host's editor starts with (e.g. a room opened from a prep plan).
    seed_problem: Mapped[str | None] = mapped_column(Text)


class PrepPlan(IdMixin, TimestampMixin, Base):
    """A goal ("Amazon SDE interview on 5 Dec") and the coach agent's day-by-day plan."""

    __tablename__ = "prep_plans"
    user_id: Mapped[uuid.UUID] = mapped_column(user_fk(), index=True, nullable=False)
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    company: Mapped[str | None] = mapped_column(String(80))
    role: Mapped[str | None] = mapped_column(String(80))
    interview_date: Mapped[date] = mapped_column(Date, nullable=False)
    focus: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    minutes_per_day: Mapped[int] = mapped_column(Integer, nullable=False)
    # building -> active -> archived
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="building")
    plan: Mapped[dict[str, Any] | None] = mapped_column(JSONB)  # {summary, days: [...]}
    proposal: Mapped[dict[str, Any] | None] = mapped_column(JSONB)  # a suggested update
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class AgentRun(IdMixin, TimestampMixin, Base):
    """One run of the coach agent: why it ran, every step it took, and what it cost."""

    __tablename__ = "agent_runs"
    plan_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("prep_plans.id", ondelete="CASCADE"), index=True, nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(user_fk(), index=True, nullable=False)
    trigger: Mapped[str] = mapped_column(String(20), nullable=False)  # create|report|manual|chat
    # queued -> running -> completed | fallback | failed
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="queued")
    steps: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    final_text: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CoachMessage(IdMixin, TimestampMixin, Base):
    __tablename__ = "coach_messages"
    plan_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("prep_plans.id", ondelete="CASCADE"), index=True, nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(user_fk(), nullable=False)
    role: Mapped[str] = mapped_column(String(10), nullable=False)  # user | coach
    content: Mapped[str] = mapped_column(Text, nullable=False)
    run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("agent_runs.id", ondelete="SET NULL")
    )


class AgentNote(IdMixin, TimestampMixin, Base):
    """The coach's long-term memory: short notes it chose to save, recalled by search."""

    __tablename__ = "agent_notes"
    user_id: Mapped[uuid.UUID] = mapped_column(user_fk(), index=True, nullable=False)
    kind: Mapped[str] = mapped_column(
        String(20), nullable=False
    )  # goal|weakness|preference|progress
    text: Mapped[str] = mapped_column(Text, nullable=False)


class AuditLog(IdMixin, TimestampMixin, Base):
    """Kept after account deletion, so user_id is deliberately not a foreign key."""

    __tablename__ = "audit_log"
    user_id: Mapped[uuid.UUID] = mapped_column(index=True, nullable=False)
    action: Mapped[str] = mapped_column(String(50), nullable=False)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
