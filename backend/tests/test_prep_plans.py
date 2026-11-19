"""Prep plans end to end: goal -> coach agent -> plan -> real interviews -> re-plan (D40)."""

from datetime import date, timedelta
from typing import Any

from httpx import AsyncClient

from app.agent.prep.plan import baseline_plan, check_proposal, plan_window
from app.agent.prep.schemas import DayProposal, Goal, PlanProposal, TaskProposal
from app.providers.base import AgentTurn, ProviderError, ToolCall
from app.providers.fake_llm import AGENT, FakeLLM
from tests.conftest import make_client, ready_profile, register
from tests.helpers import run_jobs
from tests.test_report import COMPLETE, VAGUE
from tests.wsclient import LiveServer, open_ws

IN_5_DAYS = (date.today() + timedelta(days=5)).isoformat()


async def make_plan(c: AsyncClient, **kw: Any) -> dict[str, Any]:
    body = {
        "company": "Acme",
        "role": "SDE",
        "interview_date": IN_5_DAYS,
        "focus": ["cs", "projects"],
        "minutes_per_day": 30,
        **kw,
    }
    r = await c.post("/plans", json=body)
    assert r.status_code == 201, r.text
    assert r.json()["status"] == "building"
    await run_jobs()
    plan: dict[str, Any] = (await c.get("/plans/current")).json()
    return plan


def tasks(plan: dict[str, Any]) -> list[dict[str, Any]]:
    return [t for d in plan["plan"]["days"] for t in d["tasks"]]


async def test_coach_gathers_evidence_then_builds_a_plan(user_client: AsyncClient) -> None:
    await ready_profile(user_client)
    plan = await make_plan(user_client)
    assert plan["status"] == "active" and plan["title"] == "Acme · SDE" and plan["days_left"] == 5
    assert plan["plan"]["source"] == "agent"
    days = [d["date"] for d in plan["plan"]["days"]]
    assert days[0] == date.today().isoformat() and max(days) < IN_5_DAYS  # inside the window
    run = plan["latest_run"]
    assert run["status"] == "completed" and run["input_tokens"] > 0
    used = [s["tool"] for s in run["steps"] if s["kind"] == "tool"]
    assert used.index("get_progress") < used.index("propose_plan")  # evidence before deciding
    assert all(t["status"] == "todo" and t["id"] for t in tasks(plan))


async def test_invalid_plans_are_sent_back_and_the_coach_fixes_them(
    user_client: AsyncClient, fake_llm: FakeLLM
) -> None:
    await ready_profile(user_client)
    bad = {
        "summary": "x",
        "days": [
            {
                "date": "2000-01-01",
                "focus": "x",
                "tasks": [
                    {
                        "kind": "interview",
                        "title": "t",
                        "why": "w",
                        "minutes": 15,
                        "interview_type": "cs_fundamentals",
                        "topics": ["OS: astrology"],
                    }
                ],
            }
        ],
    }
    fake_llm.queue(
        AGENT,
        AgentTurn("", (ToolCall("a", "get_progress", {}),)),
        AgentTurn("", (ToolCall("b", "propose_plan", bad),)),
    )
    plan = await make_plan(user_client)
    steps = [s for s in plan["latest_run"]["steps"] if s["tool"] == "propose_plan"]
    assert (
        steps[0]["ok"] is False
        and "Dates must be between" in steps[0]["note"]
        and "astrology" in steps[0]["note"]
    )
    assert steps[-1]["ok"] is True and plan["plan"]["source"] == "agent"


async def test_ai_outage_falls_back_to_a_rule_based_plan(
    user_client: AsyncClient, fake_llm: FakeLLM
) -> None:
    await ready_profile(user_client)
    fake_llm.queue(AGENT, ProviderError("gemini", "503 overloaded", retryable=True))
    plan = await make_plan(user_client, focus=["dsa", "cs"])
    assert plan["status"] == "active" and plan["plan"]["source"] == "baseline"
    assert plan["latest_run"]["status"] == "fallback" and "busy" in plan["latest_run"]["error"]
    kinds = [t["kind"] for t in tasks(plan)]
    assert "room" in kinds and tasks(plan)[-1]["title"] == "Full mock interview"

    room_task = next(t for t in tasks(plan) if t["kind"] == "room")
    url = (await user_client.post(f"/plans/{plan['id']}/tasks/{room_task['id']}/start")).json()[
        "url"
    ]
    room = (await user_client.get(f"/rooms/{url.rsplit('/', 1)[-1]}")).json()
    assert (
        room["seed_problem"].startswith("# ") and room["title"] == room_task["title"]
    )  # opens with the problem


async def test_doing_a_task_ticks_it_and_triggers_a_replan_to_approve(
    user_client: AsyncClient, live_server: LiveServer
) -> None:
    await ready_profile(user_client)
    plan = await make_plan(user_client)
    task = next(t for t in tasks(plan) if t["kind"] == "interview")
    url = (await user_client.post(f"/plans/{plan['id']}/tasks/{task['id']}/start")).json()["url"]
    sid = url.split("/")[2].split("?")[0]
    assert (await user_client.get(f"/sessions/{sid}")).json()["interview_type"] == "cs_fundamentals"

    ws = await open_ws(live_server, user_client, sid)  # actually do the interview
    await ws.send({"type": "session.start", "protocol_version": 1})
    await ws.until("interviewer.speaking.end")
    await ws.answer(VAGUE)
    await ws.answer(COMPLETE)
    await ws.send({"type": "session.end"})
    await ws.until("session.ended")
    await run_jobs()  # report, then the re-plan it triggers

    after = (await user_client.get("/plans/current")).json()
    assert next(t for t in tasks(after) if t["id"] == task["id"])["status"] == "done"
    assert (
        after["latest_run"]["trigger"] == "report" and after["latest_run"]["status"] == "completed"
    )
    proposal = after["proposal"]
    assert proposal and proposal["doc"]["changes"] == [
        "Fake: refreshed after your latest interview."
    ]
    assert after["version"] == 1  # nothing changes until the user approves

    accepted = (await user_client.post(f"/plans/{plan['id']}/proposal/accept")).json()
    assert accepted["version"] == 2 and accepted["proposal"] is None
    assert accepted["plan"]["changes"] == proposal["doc"]["changes"]


async def test_coach_chat_answers_and_proposes_changes_for_approval(
    user_client: AsyncClient,
) -> None:
    await ready_profile(user_client)
    plan = await make_plan(user_client)
    r = await user_client.post(
        f"/plans/{plan['id']}/messages", json={"text": "What should I do today?"}
    )
    assert r.status_code == 202
    busy = await user_client.post(f"/plans/{plan['id']}/messages", json={"text": "hello?"})
    assert busy.status_code == 409  # one coach run at a time
    await run_jobs()
    msgs = (await user_client.get(f"/plans/{plan['id']}/messages")).json()
    assert [m["role"] for m in msgs] == ["user", "coach"] and "weakest" in msgs[1]["content"]
    assert (await user_client.get("/plans/current")).json()["proposal"] is None

    await user_client.post(
        f"/plans/{plan['id']}/messages", json={"text": "Can you swap Thursday for a rest day?"}
    )
    await run_jobs()
    current = (await user_client.get("/plans/current")).json()
    assert current["proposal"]["trigger"] == "chat"
    assert (
        "approve" in (await user_client.get(f"/plans/{plan['id']}/messages")).json()[-1]["content"]
    )
    dismissed = (await user_client.post(f"/plans/{plan['id']}/proposal/dismiss")).json()
    assert dismissed["proposal"] is None and dismissed["version"] == 1


async def test_plans_are_private_and_validated(user_client: AsyncClient) -> None:
    await ready_profile(user_client)
    plan = await make_plan(user_client)
    past = await user_client.post(
        "/plans", json={"interview_date": "2000-01-01", "focus": ["cs"], "minutes_per_day": 30}
    )
    assert past.status_code == 422
    async with make_client() as other:
        await register(other, "bob@example.com")
        assert (await other.get("/plans/current")).status_code == 404
        assert (await other.get(f"/plans/{plan['id']}/messages")).status_code == 404
        assert (await other.post(f"/plans/{plan['id']}/replan")).status_code == 404
    # a new goal archives the old plan: only one active plan
    newer = await make_plan(user_client, company="Globex")
    assert newer["id"] != plan["id"] and (await user_client.get("/plans/current")).json()[
        "title"
    ].startswith("Globex")


# --- the deterministic checker and the baseline planner -----------------------------------------

GOAL = Goal(
    title="t",
    interview_date=date(2030, 1, 10),
    focus=["cs", "dsa"],
    minutes_per_day=30,
    today=date(2030, 1, 5),
)
FACTS = {"has_projects": False, "weak_answers": {("r1", 3)}, "report_ids": {"r1"}}


def proposal(*tasks_: TaskProposal, day: date = date(2030, 1, 5)) -> PlanProposal:
    return PlanProposal(summary="s", days=[DayProposal(date=day, focus="f", tasks=list(tasks_))])


def test_checker_rejects_everything_unreal() -> None:
    assert plan_window(GOAL)[0] == date(2030, 1, 5) and plan_window(GOAL)[-1] == date(2030, 1, 9)
    errs = check_proposal(
        proposal(
            TaskProposal(
                kind="interview", title="a", why="w", minutes=25, interview_type="project_deep_dive"
            ),
            TaskProposal(
                kind="practice", title="b", why="w", minutes=5, report_id="r9", turn_idx=1
            ),
            TaskProposal(kind="room", title="c", why="w", minutes=10),
        ),
        GOAL,
        FACTS,
    )
    text = " ".join(errs)
    assert (
        "budget" in text
        and "no projects" in text
        and "not one of the weak answers" in text
        and "room_problem" in text
    )
    assert (
        check_proposal(
            proposal(
                TaskProposal(
                    kind="practice", title="b", why="w", minutes=5, report_id="r1", turn_idx=3
                )
            ),
            GOAL,
            FACTS,
        )
        == []
    )
    assert (
        "Dates must be between"
        in check_proposal(
            proposal(
                TaskProposal(kind="review", title="r", why="w", minutes=5), day=date(2030, 1, 10)
            ),
            GOAL,
            FACTS,
        )[0]
    )


def test_baseline_plan_is_always_valid_and_ends_with_a_full_mock() -> None:
    progress = {"weakest_cs_subjects": ["OS"], "weakest_skills": ["depth"]}
    weak = [{"report_id": "r1", "turn_idx": 3, "missing": ["metrics"], "practised": False}]
    p = baseline_plan(GOAL, progress, weak, has_projects=False)
    assert check_proposal(p, GOAL, FACTS) == []
    assert p.days[-1].tasks[0].title == "Full mock interview" and p.days[-1].date == date(
        2030, 1, 9
    )
    assert p.days[0].tasks[0].subjects == ["os"]  # weakest subject first
    assert any(t.kind == "practice" for d in p.days for t in d.tasks)
