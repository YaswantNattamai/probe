"""Interview sessions: create (generates the plan), list, detail, and WebSocket tokens."""

import logging
import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import func, select

from app.config import get_settings
from app.deps import DB, CurrentUser
from app.engine.cs_bank import Subject, catalogue, topics_by_title
from app.engine.interview import InterviewState, save_state
from app.engine.plan import CustomTopicError, PlanError, build_plan, custom_topics, max_topics_for
from app.errors import AppError, not_found
from app.models import InterviewPlanRow, InterviewSession, Report, Turn
from app.providers.base import ProviderError, track_usage
from app.providers.registry import get_llm
from app.schemas.ai import CandidateProfile, Difficulty, InterviewPlan, InterviewType, Persona
from app.security import create_token
from app.services.limits import (
    check_rate,
    cost_usd,
    refund_minutes,
    require_tokens,
    reserve_minutes,
)
from app.services.profiles import latest_profile
from app.services.usage import record_usage

router = APIRouter(prefix="/sessions", tags=["sessions"])
log = logging.getLogger(__name__)


CustomTopic = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=80)]


def fundamentals_capacity(interview_type: str, duration_s: int) -> int:
    """How many fundamentals topics fit: all slots in a CS round; a mixed round keeps one
    project and one behavioural topic."""
    slots = max_topics_for(duration_s)
    return slots if interview_type == "cs_fundamentals" else max(1, slots - 2)


class SessionCreate(BaseModel):
    interview_type: InterviewType
    difficulty: Difficulty = "medium"
    persona: Persona = "friendly"
    duration_minutes: int = Field(default=15, ge=5, le=45)
    # CS fundamentals / mixed only: which subjects to ask about. Empty = all of them.
    subjects: list[Subject] = Field(default_factory=list, max_length=5)
    # Exact bank topics to ask about (titles from GET /sessions/cs-topics), and topics the
    # candidate typed. Either replaces random selection from the subjects (D38).
    topics: list[str] = Field(default_factory=list, max_length=12)
    custom_topics: list[CustomTopic] = Field(default_factory=list, max_length=5)


class SessionOut(BaseModel):
    id: uuid.UUID
    interview_type: str
    difficulty: str
    persona: str
    duration_s: int
    status: str
    created_at: datetime
    started_at: datetime | None
    ended_at: datetime | None
    subjects: list[str] = Field(default_factory=list)
    # The list shows report progress inline: pending/processing -> "Generating report…".
    report_id: uuid.UUID | None = None
    report_status: str | None = None


class TopicOut(BaseModel):
    title: str
    kind: str


class TurnOut(BaseModel):
    idx: int
    speaker: str
    text: str
    interrupted: bool
    started_at: datetime


class SessionDetail(SessionOut):
    topics: list[TopicOut]
    turns: list[TurnOut]
    llm_input_tokens: int = 0
    llm_output_tokens: int = 0
    llm_cost_usd: float = 0.0


class SessionPage(BaseModel):
    items: list[SessionOut]
    total: int
    limit: int
    offset: int


class WsToken(BaseModel):
    token: str
    expires_in: int


def _out(s: InterviewSession) -> SessionOut:
    return SessionOut(
        id=s.id,
        interview_type=s.interview_type,
        difficulty=s.difficulty,
        persona=s.persona,
        duration_s=s.duration_s,
        status=s.status,
        created_at=s.created_at,
        started_at=s.started_at,
        ended_at=s.ended_at,
        subjects=list(s.subjects or []),
    )


async def owned_session(db: DB, session_id: uuid.UUID, user_id: uuid.UUID) -> InterviewSession:
    s = await db.get(InterviewSession, session_id)
    if s is None or s.user_id != user_id:
        raise not_found("Session")
    return s


RECENT_SESSIONS_FOR_VARIETY = 5


async def _recently_asked_titles(db: DB, user_id: uuid.UUID) -> set[str]:
    """Topic titles from the user's last few interviews, so repeat practice gets new questions."""
    recent = (
        select(InterviewSession.id)
        .where(InterviewSession.user_id == user_id)
        .order_by(InterviewSession.created_at.desc())
        .limit(RECENT_SESSIONS_FOR_VARIETY)
    )
    plans = await db.scalars(
        select(InterviewPlanRow.plan).where(InterviewPlanRow.session_id.in_(recent))
    )
    return {t.get("title", "") for p in plans for t in p.get("topics", [])}


@router.get("/cs-topics")
async def cs_topics(_: CurrentUser) -> dict[str, Any]:
    """The question bank's subjects and topics (for the topic picker), and how many topics fit
    each duration."""
    return {
        "subjects": catalogue(),
        "capacity": {
            str(m): {t: fundamentals_capacity(t, m * 60) for t in ("cs_fundamentals", "mixed")}
            for m in (5, 10, 15, 20, 30, 45)
        },
    }


@router.post("", status_code=201)
async def create_session(body: SessionCreate, user: CurrentUser, db: DB) -> SessionDetail:
    s = get_settings()
    await check_rate("sessions", user.id, s.sessions_per_hour, 3600)
    await require_tokens(user.id)
    profile_row = await latest_profile(db, user.id)
    if profile_row is None:
        raise AppError(409, "no_profile", "Upload your resume and review your profile first")
    profile = CandidateProfile.model_validate(profile_row.data)
    if body.interview_type in ("project_deep_dive", "mixed") and not (
        profile.projects or profile.experience
    ):
        raise AppError(422, "no_projects", "Add at least one project or experience to your profile")

    duration_s = body.duration_minutes * 60
    asks_fundamentals = body.interview_type in ("cs_fundamentals", "mixed")
    subjects: list[str] = list(dict.fromkeys(body.subjects)) if asks_fundamentals else []
    recently_asked = await _recently_asked_titles(db, user.id) if asks_fundamentals else set()
    chosen = list(dict.fromkeys(body.topics)) if asks_fundamentals else []
    typed = list(dict.fromkeys(body.custom_topics)) if asks_fundamentals else []
    try:
        picked = topics_by_title(chosen)
    except KeyError as exc:
        raise AppError(422, "unknown_topic", f"Unknown topic: {exc.args[0]}") from exc
    capacity = fundamentals_capacity(body.interview_type, duration_s)
    if len(picked) + len(typed) > capacity:
        raise AppError(
            422,
            "too_many_topics",
            f"A {body.duration_minutes}-minute interview fits at most {capacity} "
            f"{'topic' if capacity == 1 else 'topics'}. Remove some or choose a longer duration.",
            {"capacity": capacity},
        )
    await reserve_minutes(user.id, body.duration_minutes)
    session = InterviewSession(
        user_id=user.id,
        profile_id=profile_row.id,
        interview_type=body.interview_type,
        difficulty=body.difficulty,
        persona=body.persona,
        duration_s=duration_s,
        subjects=subjects,
        status="planning",
    )
    db.add(session)
    await db.commit()

    try:
        with track_usage() as usage:
            selected = picked + await custom_topics(get_llm(), typed, body.difficulty)
            plan = await build_plan(
                get_llm(),
                profile,
                body.interview_type,
                body.difficulty,
                duration_s,
                subjects=subjects,
                recently_asked=recently_asked,
                selected=selected,
            )
    except CustomTopicError as exc:
        session.status, session.error = "failed", "Custom topic rejected"
        await db.commit()
        await refund_minutes(user.id, body.duration_minutes)
        raise AppError(
            422,
            "topic_not_supported",
            f"“{exc.topic}” doesn't look like a computer science topic we can ask about. "
            "Try naming a concept or technology, e.g. “Java collections” or “REST APIs”.",
            {"topic": exc.topic},
        ) from exc
    except (PlanError, ProviderError) as exc:
        log.warning(
            "plan generation failed", extra={"session_id": str(session.id), "err": str(exc)}
        )
        session.status, session.error = "failed", "Could not prepare the interview"
        await db.commit()
        await refund_minutes(user.id, body.duration_minutes)
        raise AppError(
            503, "plan_failed", "Could not prepare your interview right now. Please try again."
        ) from exc

    db.add(InterviewPlanRow(session_id=session.id, plan=plan.model_dump()))
    session.status = "ready"
    await db.commit()
    await record_usage(db, session.id, user.id, usage)
    await save_state(
        InterviewState(
            session_id=str(session.id),
            user_id=str(user.id),
            persona=body.persona,
            difficulty=body.difficulty,
            interview_type=body.interview_type,
            duration_s=duration_s,
            plan=plan,
        )
    )
    await db.refresh(session)
    return SessionDetail(
        **_out(session).model_dump(),
        topics=[TopicOut(title=t.title, kind=t.kind) for t in plan.topics],
        turns=[],
    )


@router.get("")
async def list_sessions(
    user: CurrentUser,
    db: DB,
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
) -> SessionPage:
    base = select(InterviewSession).where(InterviewSession.user_id == user.id)
    total = await db.scalar(select(func.count()).select_from(base.subquery()))
    rows = list(
        await db.scalars(
            base.order_by(InterviewSession.created_at.desc()).limit(limit).offset(offset)
        )
    )
    reports = {
        r.session_id: r
        for r in await db.scalars(select(Report).where(Report.session_id.in_([s.id for s in rows])))
    }
    items = []
    for s in rows:
        out = _out(s)
        if (r := reports.get(s.id)) is not None:
            out.report_id, out.report_status = r.id, r.status
        items.append(out)
    return SessionPage(items=items, total=total or 0, limit=limit, offset=offset)


@router.get("/{session_id}")
async def get_session(session_id: uuid.UUID, user: CurrentUser, db: DB) -> SessionDetail:
    s = await owned_session(db, session_id, user.id)
    plan_row = await db.scalar(select(InterviewPlanRow).where(InterviewPlanRow.session_id == s.id))
    plan = InterviewPlan.model_validate(plan_row.plan) if plan_row else InterviewPlan(topics=[])
    turns = await db.scalars(select(Turn).where(Turn.session_id == s.id).order_by(Turn.idx))
    return SessionDetail(
        **_out(s).model_dump(),
        llm_input_tokens=s.llm_input_tokens,
        llm_output_tokens=s.llm_output_tokens,
        llm_cost_usd=cost_usd(s.llm_input_tokens, s.llm_output_tokens),
        topics=[TopicOut(title=t.title, kind=t.kind) for t in plan.topics],
        turns=[
            TurnOut(
                idx=t.idx,
                speaker=t.speaker,
                text=t.text,
                interrupted=t.interrupted,
                started_at=t.started_at,
            )
            for t in turns
        ],
    )


@router.post("/{session_id}/ws-token")
async def ws_token(session_id: uuid.UUID, user: CurrentUser, db: DB) -> WsToken:
    """A ~60 s single-session token for opening the interview WebSocket.

    Browsers cannot set headers on WebSocket requests, and cookies on a cross-origin
    upgrade are unreliable, so the socket authenticates with this token in the query string.
    It is short-lived and scoped to one session, so a leaked URL is near-useless.
    """
    s = await owned_session(db, session_id, user.id)
    await check_rate("ws", user.id, get_settings().ws_tokens_per_10_min, 600)
    if s.status not in ("ready", "active"):
        raise AppError(409, "session_not_open", f"Session is {s.status}")
    ttl = get_settings().ws_token_ttl_s
    return WsToken(token=create_token(user.id, "ws", ttl, {"sid": str(session_id)}), expires_in=ttl)
