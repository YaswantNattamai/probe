"""Prep plans API: set a goal, watch the coach work, act on the plan, chat with the coach (D40)."""

import uuid
from datetime import date, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field, StringConstraints, model_validator
from sqlalchemy import select

from app.agent.prep.schemas import Focus
from app.deps import DB, CurrentUser
from app.errors import AppError, not_found
from app.models import AgentRun, CoachMessage, PrepPlan
from app.services import prep
from app.services.limits import check_rate, require_tokens

router = APIRouter(prefix="/plans", tags=["prep plans"])

Text = Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)]


class PlanCreate(BaseModel):
    company: Text | None = None
    role: Text | None = None
    interview_date: date
    focus: list[Focus] = Field(min_length=1, max_length=4)
    minutes_per_day: int = Field(ge=10, le=180)

    @model_validator(mode="after")
    def _future(self) -> "PlanCreate":
        today = date.today()
        if not today <= self.interview_date <= today + timedelta(days=90):
            raise ValueError("interview_date must be between today and 90 days from now")
        return self


class RunOut(BaseModel):
    id: uuid.UUID
    trigger: str
    status: str
    steps: list[dict[str, Any]]
    error: str | None
    input_tokens: int
    output_tokens: int
    created_at: datetime
    finished_at: datetime | None


class PlanOut(BaseModel):
    id: uuid.UUID
    title: str
    company: str | None
    role: str | None
    interview_date: date
    days_left: int
    focus: list[str]
    minutes_per_day: int
    status: str
    plan: dict[str, Any] | None
    proposal: dict[str, Any] | None
    version: int
    latest_run: RunOut | None


class MessageOut(BaseModel):
    id: uuid.UUID
    role: str
    content: str
    created_at: datetime


class MessageIn(BaseModel):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=800)]


class TaskStatusIn(BaseModel):
    status: Literal["todo", "done", "skipped"]


def _run_out(r: AgentRun) -> RunOut:
    return RunOut(
        id=r.id,
        trigger=r.trigger,
        status=r.status,
        steps=r.steps,
        error=r.error,
        input_tokens=r.input_tokens,
        output_tokens=r.output_tokens,
        created_at=r.created_at,
        finished_at=r.finished_at,
    )


async def _out(db: DB, plan: PrepPlan) -> PlanOut:
    latest = await db.scalar(
        select(AgentRun)
        .where(AgentRun.plan_id == plan.id)
        .order_by(AgentRun.created_at.desc())
        .limit(1)
    )
    return PlanOut(
        id=plan.id,
        title=plan.title,
        company=plan.company,
        role=plan.role,
        interview_date=plan.interview_date,
        days_left=(plan.interview_date - date.today()).days,
        focus=plan.focus,
        minutes_per_day=plan.minutes_per_day,
        status=plan.status,
        plan=plan.plan,
        proposal=plan.proposal,
        version=plan.version,
        latest_run=_run_out(latest) if latest else None,
    )


async def _owned(db: DB, plan_id: uuid.UUID, user_id: uuid.UUID) -> PrepPlan:
    plan = await db.get(PrepPlan, plan_id)
    if plan is None or plan.user_id != user_id:
        raise not_found("Plan")
    return plan


@router.post("", status_code=201)
async def create_plan(body: PlanCreate, user: CurrentUser, db: DB) -> PlanOut:
    """One active plan per user: a new goal archives the previous plan."""
    await check_rate("plans", user.id, 10, 3600)
    await require_tokens(user.id)
    existing = await prep.active_plan(db, user.id)
    if existing is not None:
        existing.status = "archived"
    title = " · ".join(x for x in (body.company, body.role) if x) or "Interview prep"
    plan = PrepPlan(
        user_id=user.id,
        title=title[:120],
        company=body.company,
        role=body.role,
        interview_date=body.interview_date,
        focus=list(dict.fromkeys(body.focus)),
        minutes_per_day=body.minutes_per_day,
        status="building",
    )
    db.add(plan)
    await db.commit()
    await prep.start_run(db, plan, "create")
    return await _out(db, plan)


@router.get("/current")
async def current_plan(user: CurrentUser, db: DB) -> PlanOut:
    plan = await prep.active_plan(db, user.id)
    if plan is None:
        raise not_found("Plan")
    return await _out(db, plan)


@router.get("/{plan_id}/runs")
async def list_runs(plan_id: uuid.UUID, user: CurrentUser, db: DB) -> list[RunOut]:
    """Every coach run for this plan: what triggered it, each step, and what it cost."""
    await _owned(db, plan_id, user.id)
    rows = await db.scalars(
        select(AgentRun)
        .where(AgentRun.plan_id == plan_id)
        .order_by(AgentRun.created_at.desc())
        .limit(20)
    )
    return [_run_out(r) for r in rows]


@router.post("/{plan_id}/proposal/accept")
async def accept_proposal(plan_id: uuid.UUID, user: CurrentUser, db: DB) -> PlanOut:
    plan = await _owned(db, plan_id, user.id)
    if plan.proposal is None:
        raise AppError(409, "no_proposal", "There is no suggested update")
    plan.plan, plan.proposal, plan.version = plan.proposal["doc"], None, plan.version + 1
    await db.commit()
    return await _out(db, plan)


@router.post("/{plan_id}/proposal/dismiss")
async def dismiss_proposal(plan_id: uuid.UUID, user: CurrentUser, db: DB) -> PlanOut:
    plan = await _owned(db, plan_id, user.id)
    plan.proposal = None
    await db.commit()
    return await _out(db, plan)


@router.post("/{plan_id}/tasks/{task_id}/start")
async def start_task(plan_id: uuid.UUID, task_id: str, user: CurrentUser, db: DB) -> dict[str, str]:
    plan = await _owned(db, plan_id, user.id)
    task = prep.find_task(plan, task_id)
    if task is None:
        raise not_found("Task")
    if task.get("session_id") and task["kind"] == "interview" and task["status"] == "in_progress":
        return {"url": f"/interviews/{task['session_id']}"}  # already started: resume it
    if task.get("room_id") and task["kind"] == "room":
        return {"url": f"/room/{task['room_id']}"}
    return {"url": await prep.start_task(db, plan, task, user)}


@router.patch("/{plan_id}/tasks/{task_id}")
async def set_task_status(
    plan_id: uuid.UUID, task_id: str, body: TaskStatusIn, user: CurrentUser, db: DB
) -> PlanOut:
    plan = await _owned(db, plan_id, user.id)
    task = prep.find_task(plan, task_id)
    if task is None:
        raise not_found("Task")
    task["status"] = body.status
    prep.save_plan(plan)
    await db.commit()
    return await _out(db, plan)


@router.post("/{plan_id}/replan", status_code=202)
async def replan(plan_id: uuid.UUID, user: CurrentUser, db: DB) -> RunOut:
    plan = await _owned(db, plan_id, user.id)
    await check_rate("replan", user.id, 10, 3600)
    await require_tokens(user.id)
    if plan.status != "active":
        raise AppError(409, "plan_not_ready", "The plan is still being built")
    if (running := await prep.run_in_progress(db, plan.id)) is not None:
        return _run_out(running)
    return _run_out(await prep.start_run(db, plan, "manual"))


@router.get("/{plan_id}/messages")
async def list_messages(plan_id: uuid.UUID, user: CurrentUser, db: DB) -> list[MessageOut]:
    await _owned(db, plan_id, user.id)
    rows = await db.scalars(
        select(CoachMessage)
        .where(CoachMessage.plan_id == plan_id)
        .order_by(CoachMessage.created_at)
    )
    return [
        MessageOut(id=m.id, role=m.role, content=m.content, created_at=m.created_at) for m in rows
    ]


@router.post("/{plan_id}/messages", status_code=202)
async def send_message(plan_id: uuid.UUID, body: MessageIn, user: CurrentUser, db: DB) -> RunOut:
    plan = await _owned(db, plan_id, user.id)
    await check_rate("coach_chat", user.id, 30, 3600)
    await require_tokens(user.id)
    if await prep.run_in_progress(db, plan.id) is not None:
        raise AppError(409, "coach_busy", "Your coach is still working. Try again in a moment.")
    db.add(CoachMessage(plan_id=plan.id, user_id=user.id, role="user", content=body.text))
    await db.commit()
    return _run_out(await prep.start_run(db, plan, "chat"))


@router.post("/{plan_id}/archive")
async def archive(plan_id: uuid.UUID, user: CurrentUser, db: DB) -> PlanOut:
    plan = await _owned(db, plan_id, user.id)
    plan.status = "archived"
    await db.commit()
    return await _out(db, plan)
