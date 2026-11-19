"""Prep plans: running the coach agent and connecting its plan to the rest of Probe (D40).

Event-driven loop: a finished interview report triggers a re-plan run in the background; the
result is a proposal the user accepts or dismisses (human in the loop). Plan creation falls
back to a rule-based planner when the AI is unavailable, so it never fails outright.
"""

import logging
import secrets
import uuid
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.agent.loop import Budget, Step, run_agent
from app.agent.prep.data import DbPrepData, progress_summary
from app.agent.prep.plan import baseline_plan, to_plan_doc
from app.agent.prep.prompts import chat_turn, goal_block, system_prompt
from app.agent.prep.schemas import Goal
from app.agent.prep.tools import CoachContext, Mode, build_tools
from app.db import SessionLocal
from app.jobs.queue import enqueue
from app.models import AgentRun, CoachMessage, CollabRoom, InterviewSession, PrepPlan, Report
from app.providers.base import ProviderError, UserTurn
from app.providers.registry import get_llm
from app.services.limits import add_tokens

log = logging.getLogger(__name__)
BUDGET = Budget(max_steps=8, max_calls_per_tool=3, max_tokens=80_000, deadline_s=240)
MODE_FOR_TRIGGER: dict[str, Mode] = {
    "create": "create",
    "report": "replan",
    "manual": "replan",
    "chat": "chat",
}


def goal_of(plan: PrepPlan, today: date | None = None) -> Goal:
    return Goal(
        title=plan.title,
        company=plan.company,
        role=plan.role,
        interview_date=plan.interview_date,
        focus=plan.focus,
        minutes_per_day=plan.minutes_per_day,
        today=min(today or date.today(), plan.interview_date),
    )


async def active_plan(db: AsyncSession, user_id: uuid.UUID) -> PrepPlan | None:
    return await db.scalar(
        select(PrepPlan)
        .where(PrepPlan.user_id == user_id, PrepPlan.status.in_(("building", "active")))
        .order_by(PrepPlan.created_at.desc())
    )


async def run_in_progress(db: AsyncSession, plan_id: uuid.UUID) -> AgentRun | None:
    return await db.scalar(
        select(AgentRun).where(
            AgentRun.plan_id == plan_id, AgentRun.status.in_(("queued", "running"))
        )
    )


async def start_run(db: AsyncSession, plan: PrepPlan, trigger: str) -> AgentRun:
    run = AgentRun(
        plan_id=plan.id, user_id=plan.user_id, trigger=trigger, status="queued", steps=[]
    )
    db.add(run)
    await db.commit()
    await db.refresh(run)
    await enqueue("run_coach", str(run.id), job_id=f"run_coach:{run.id}")
    return run


async def execute_run(run_id: uuid.UUID) -> str:
    """The background job: run the agent, then apply its outcome."""
    async with SessionLocal() as db:
        run = await db.get(AgentRun, run_id)
        if run is None or run.status not in ("queued", "running"):
            return "skipped"
        plan = await db.get(PrepPlan, run.plan_id)
        if plan is None:
            return "skipped"
        run.status = "running"
        await db.commit()

        mode = MODE_FOR_TRIGGER[run.trigger]
        goal = goal_of(plan)
        data = DbPrepData(db, plan.user_id)
        reports = await data.reports()
        ctx = CoachContext(
            data=data,
            goal=goal,
            mode=mode,
            current_plan=plan.plan,
            facts={
                "has_projects": bool((p := await data.profile()) and (p.projects or p.experience)),
                "weak_answers": {
                    (r["report_id"], w["turn_idx"]) for r in reports for w in r["weak_answers"]
                },
                "report_ids": {r["report_id"] for r in reports},
            },
        )
        if mode == "chat":
            messages = list(
                await db.scalars(
                    select(CoachMessage)
                    .where(CoachMessage.plan_id == plan.id)
                    .order_by(CoachMessage.created_at)
                )
            )
            latest = messages[-1].content if messages and messages[-1].role == "user" else ""
            prompt = chat_turn(goal, [(m.role, m.content) for m in messages[:-1]], latest)
        else:
            prompt = goal_block(goal)

        async def on_step(step: Step) -> None:  # live progress for the UI
            run.steps = [*run.steps, step.as_dict()]
            await db.commit()

        result = None
        try:
            result = await run_agent(
                get_llm(),
                system_prompt(mode),
                [UserTurn(prompt)],
                build_tools(ctx),
                budget=BUDGET,
                on_step=on_step,
            )
            run.input_tokens, run.output_tokens = result.input_tokens, result.output_tokens
            await add_tokens(plan.user_id, result.input_tokens + result.output_tokens)
        except ProviderError as exc:
            log.warning("coach agent unavailable", extra={"run_id": str(run.id), "err": str(exc)})
            run.error = "The AI coach is busy right now."
        except Exception:  # noqa: BLE001 - a run must always end in a terminal state
            log.exception("coach agent crashed", extra={"run_id": str(run.id)})
            run.error = "The coach ran into a problem."

        await _apply_outcome(
            db,
            run,
            plan,
            ctx,
            mode,
            reports,
            result.final_text if result else "",
            result.stop_reason if result else "",
        )
        run.finished_at = datetime.now(UTC)
        await db.commit()
        return run.status


async def _apply_outcome(
    db: AsyncSession,
    run: AgentRun,
    plan: PrepPlan,
    ctx: CoachContext,
    mode: Mode,
    reports: list[dict[str, Any]],
    final_text: str,
    stop_reason: str,
) -> None:
    proposal = ctx.proposal
    if mode == "create":
        if proposal is None:
            # Graceful degradation: a rule-based plan from the same evidence.
            progress = progress_summary(reports, await ctx.data.missed_targets())
            done = await ctx.data.practised()
            weak = [
                {
                    "report_id": r["report_id"],
                    **w,
                    "practised": (r["report_id"], w["turn_idx"]) in done,
                }
                for r in reversed(reports)
                for w in r["weak_answers"]
            ]
            proposal = baseline_plan(ctx.goal, progress, weak, ctx.facts["has_projects"])
            run.status = "fallback"
            run.error = (
                run.error
                or f"The coach couldn't finish ({stop_reason or 'no plan'}), "
                "so this is a basic plan."
            )
            source = "baseline"
        else:
            run.status, source = "completed", "agent"
        plan.plan = to_plan_doc(proposal, source, None, ctx.goal.today)
        plan.status, plan.version = "active", plan.version + 1
        return
    if mode == "replan":
        if proposal is None:
            run.status = "failed"
            run.error = (
                run.error or f"The coach couldn't update the plan ({stop_reason or 'no proposal'})."
            )
            return
        plan.proposal = {
            "doc": to_plan_doc(proposal, "agent", plan.plan, ctx.goal.today),
            "trigger": run.trigger,
            "run_id": str(run.id),
            "created_at": datetime.now(UTC).isoformat(),
        }
        run.status = "completed"
        return
    # chat
    if proposal is not None:
        plan.proposal = {
            "doc": to_plan_doc(proposal, "agent", plan.plan, ctx.goal.today),
            "trigger": "chat",
            "run_id": str(run.id),
            "created_at": datetime.now(UTC).isoformat(),
        }
    reply = final_text.strip() or (
        "I've suggested an update to your plan."
        if proposal
        else "I couldn't reach the AI coach just now. Please try again in a minute."
    )
    db.add(
        CoachMessage(
            plan_id=plan.id, user_id=plan.user_id, role="coach", content=reply[:2000], run_id=run.id
        )
    )
    run.status = "completed" if final_text or proposal else "failed"


# --- tasks -------------------------------------------------------------------------------------


def find_task(plan: PrepPlan, task_id: str) -> dict[str, Any] | None:
    for day in (plan.plan or {}).get("days", []):
        for t in day["tasks"]:
            if t["id"] == task_id:
                found: dict[str, Any] = t
                return found
    return None


def save_plan(plan: PrepPlan) -> None:
    flag_modified(plan, "plan")


async def start_task(db: AsyncSession, plan: PrepPlan, task: dict[str, Any], user: Any) -> str:
    """Turn a task into the real thing (the user's click, never the agent's). Returns a URL."""
    from app.api.sessions import SessionCreate, create_session  # avoid an import cycle

    params = task.get("params", {})
    if task["kind"] == "interview":
        body = SessionCreate(
            interview_type=params.get("interview_type", "cs_fundamentals"),
            difficulty=params.get("difficulty") or "medium",
            duration_minutes=max(5, min(45, int(task["minutes"]) // 5 * 5 or 5)),
            subjects=params.get("subjects", []),
            topics=params.get("topics", []),
        )
        session = await create_session(body, user, db)
        task["session_id"], task["status"] = str(session.id), "in_progress"
        save_plan(plan)
        await db.commit()
        return f"/interviews/{session.id}{'?mode=voice' if params.get('voice', True) else ''}"
    if task["kind"] == "room":
        room = CollabRoom(
            owner_id=plan.user_id,
            title=task["title"][:120],
            host_name=user.email.split("@")[0][:40],
            invite_token=secrets.token_urlsafe(18),
            status="active",
            seed_problem=params.get("room_problem"),
        )
        db.add(room)
        await db.flush()
        task["room_id"], task["status"] = str(room.id), "in_progress"
        save_plan(plan)
        await db.commit()
        return f"/room/{room.id}"
    report = (
        await db.get(Report, uuid.UUID(params["report_id"])) if params.get("report_id") else None
    )
    if report is None or report.user_id != plan.user_id:
        return "/interviews"
    if task["kind"] == "review":
        task["status"] = "done"
        save_plan(plan)
        await db.commit()
    anchor = f"#answer-{params['turn_idx']}" if task["kind"] == "practice" else ""
    return f"/interviews/{report.session_id}/report{anchor}"


# --- events from the rest of the app -----------------------------------------------------------


async def after_report(db: AsyncSession, session: InterviewSession) -> None:
    """A report finished: tick the task it belonged to, then let the coach re-plan."""
    plan = await active_plan(db, session.user_id)
    if plan is None or plan.status != "active":
        return
    for day in (plan.plan or {}).get("days", []):
        for t in day["tasks"]:
            if t.get("session_id") == str(session.id):
                t["status"] = "done"
    save_plan(plan)
    await db.commit()
    if await run_in_progress(db, plan.id) is None:
        await start_run(db, plan, "report")


async def after_practice(
    db: AsyncSession, user_id: uuid.UUID, report_id: uuid.UUID, turn_idx: int
) -> None:
    plan = await active_plan(db, user_id)
    if plan is None:
        return
    changed = False
    for day in (plan.plan or {}).get("days", []):
        for t in day["tasks"]:
            p = t.get("params", {})
            if (
                t["kind"] == "practice"
                and p.get("report_id") == str(report_id)
                and p.get("turn_idx") == turn_idx
            ):
                t["status"], changed = "done", True
    if changed:
        save_plan(plan)
        await db.commit()
