"""Evaluate the prep coach agent against scenarios with known weaknesses (D40).

The agent runs with the exact production tools and prompts, but over fixture data
(eval/agent_scenarios.yaml) instead of the database. Each plan is graded on:
  - valid:            the agent produced a plan that passed the checker within its budget
  - evidence_first:   it read progress and weak answers before proposing
  - targets_weak:     the weakest CS subjects appear in the first half of the plan
  - covers_types:     required interview types appear
  - practises_weak:   unpractised weak answers are scheduled for practice
  - skips_practised:  already-practised answers are not scheduled again
  - has_room:         coding rooms when DSA is in focus
  - respects_profile: no project interviews when the candidate has no projects
  - final_mock:       a full mock interview on the last day
The rule-based baseline planner is graded on the same checks, so the report shows what the
agent adds over simple rules. Also recorded: self-corrections, steps, tokens. The agent has no
tool that acts without approval, so "actions without approval" is 0 by construction.

Usage (from backend/):
    .venv/Scripts/python.exe ../eval/run_agent_eval.py            # LLM_PROVIDER from .env
    .venv/Scripts/python.exe ../eval/run_agent_eval.py --fake     # offline, scripted coach
    .venv/Scripts/python.exe ../eval/run_agent_eval.py --min-score 0.8 --rpm 12
"""

import argparse
import asyncio
import json
import sys
import time
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "backend"))

from app.agent.loop import run_agent  # noqa: E402
from app.agent.prep.data import progress_summary  # noqa: E402
from app.agent.prep.plan import baseline_plan  # noqa: E402
from app.agent.prep.prompts import goal_block, system_prompt  # noqa: E402
from app.agent.prep.schemas import Goal, PlanProposal  # noqa: E402
from app.agent.prep.tools import BUDGET, CoachContext, build_tools  # noqa: E402
from app.providers.base import LLMProvider, ProviderError, UserTurn  # noqa: E402
from app.schemas.ai import CandidateProfile, Project  # noqa: E402

TODAY = date(2030, 3, 4)
SUBJECT_PREFIX = {
    "dbms": "DBMS:",
    "os": "OS:",
    "networks": "Networks:",
    "dsa": "DSA:",
    "oop": "OOP:",
}


class FixtureData:
    """PrepData over a scenario (same interface the database version implements)."""

    def __init__(self, sc: dict[str, Any]) -> None:
        self.sc = sc
        self.saved: list[dict[str, str]] = []

    async def profile(self) -> CandidateProfile | None:
        if not self.sc.get("has_projects"):
            return CandidateProfile(name="Test", skills=["Python"])
        return CandidateProfile(
            name="Test",
            skills=["Python", "SQL"],
            projects=[Project(name="SketchGuess"), Project(name="ExpenseSplit")],
        )

    async def reports(self) -> list[dict[str, Any]]:
        out = []
        for i, r in enumerate(self.sc.get("reports", [])):
            overall = r["overall"]
            vals = [v for v in overall.values() if v is not None]
            out.append(
                {
                    "report_id": f"r{i}",
                    "session_id": f"s{i}",
                    "date": (TODAY - timedelta(days=10 - i)).isoformat(),
                    "interview_type": "mixed",
                    "overall_score": round(sum(vals) / len(vals), 2) if vals else None,
                    "overall": overall,
                    "topics": [
                        {
                            "title": t["title"],
                            "kind": "fundamentals" if ":" in t["title"] else "project",
                            "scores": t["scores"],
                        }
                        for t in r["topics"]
                    ],
                    "weak_answers": r.get("weak_answers", []),
                }
            )
        return out

    async def missed_targets(self) -> Counter[str]:
        return Counter(
            m
            for r in self.sc.get("reports", [])
            for w in r.get("weak_answers", [])
            for m in w["missing"]
        )

    async def practised(self) -> set[tuple[str, int]]:
        return {(f"r{i}", t) for i, t in self.sc.get("practised", [])}

    async def notes(self) -> list[dict[str, str]]:
        return list(self.saved)

    async def save_note(self, kind: str, text: str) -> None:
        self.saved.append({"kind": kind, "text": text, "date": TODAY.isoformat()})


def goal_for(sc: dict[str, Any]) -> Goal:
    g = sc["goal"]
    return Goal(
        title=sc["id"],
        interview_date=TODAY + timedelta(days=g["days"]),
        focus=g["focus"],
        minutes_per_day=g["minutes_per_day"],
        today=TODAY,
    )


def grade(plan: PlanProposal | None, sc: dict[str, Any]) -> dict[str, bool]:
    exp = sc.get("expect", {})
    if plan is None:
        return {"valid": False}
    tasks = [t for d in plan.days for t in d.tasks]
    half = plan.days[: max(1, (len(plan.days) + 1) // 2)]
    early = [t for d in half for t in d.tasks]

    def covers(subject: str, ts: list[Any]) -> bool:
        return any(
            subject in t.subjects or any(x.startswith(SUBJECT_PREFIX[subject]) for x in t.topics)
            for t in ts
        )

    practice = {(t.report_id, t.turn_idx) for t in tasks if t.kind == "practice"}
    checks = {"valid": True}
    if exp.get("subjects"):
        checks["targets_weak"] = all(covers(s, early) for s in exp["subjects"])
    if exp.get("types"):
        types = {t.interview_type for t in tasks if t.kind == "interview"}
        checks["covers_types"] = all(x in types for x in exp["types"])
    if exp.get("practise"):
        checks["practises_weak"] = all((f"r{i}", t) in practice for i, t in exp["practise"])
    if exp.get("not_practise"):
        checks["skips_practised"] = not any(
            (f"r{i}", t) in practice for i, t in exp["not_practise"]
        )
    if exp.get("room"):
        checks["has_room"] = any(t.kind == "room" for t in tasks)
    if exp.get("no_projects"):
        checks["respects_profile"] = not any(
            t.interview_type in ("project_deep_dive", "mixed")
            for t in tasks
            if t.kind == "interview"
        )
    if exp.get("final_mock"):
        last = plan.days[-1]
        checks["final_mock"] = last.date == max(
            TODAY, goal_for(sc).interview_date - timedelta(days=1)
        ) and any(t.kind == "interview" and t.minutes >= 20 for t in last.tasks)
    return checks


def score(checks: dict[str, bool]) -> float:
    return sum(checks.values()) / len(checks) if checks else 0.0


async def run_one(llm: LLMProvider, sc: dict[str, Any]) -> dict[str, Any]:
    data = FixtureData(sc)
    goal = goal_for(sc)
    reports = await data.reports()
    ctx = CoachContext(
        data=data,
        goal=goal,
        mode="create",
        facts={
            "has_projects": bool(sc.get("has_projects")),
            "weak_answers": {
                (r["report_id"], w["turn_idx"]) for r in reports for w in r["weak_answers"]
            },
            "report_ids": {r["report_id"] for r in reports},
        },
    )
    started = time.perf_counter()
    try:
        result = await run_agent(
            llm,
            system_prompt("create"),
            [UserTurn(goal_block(goal))],
            build_tools(ctx),
            budget=BUDGET,
        )
        steps = result.steps
        tokens = result.input_tokens + result.output_tokens
        error = "" if ctx.proposal else (result.stop_reason or "no plan")
    except ProviderError as exc:
        steps, tokens, error = [], 0, str(exc)[:200]
    tools = [s.tool for s in steps if s.kind == "tool"]
    first_propose = tools.index("propose_plan") if "propose_plan" in tools else len(tools)
    agent_checks = grade(ctx.proposal, sc)
    if ctx.proposal is not None:
        agent_checks["evidence_first"] = {"get_progress", "get_weak_answers"} <= set(
            tools[:first_propose]
        )

    done = await data.practised()
    weak = [
        {"report_id": r["report_id"], **w, "practised": (r["report_id"], w["turn_idx"]) in done}
        for r in reversed(reports)
        for w in r["weak_answers"]
    ]
    base = baseline_plan(
        goal,
        progress_summary(reports, await data.missed_targets()),
        weak,
        bool(sc.get("has_projects")),
    )
    base_checks = grade(base, sc)
    return {
        "id": sc["id"],
        "agent": {
            "checks": agent_checks,
            "score": round(score(agent_checks), 3),
            "steps": len(tools),
            "tool_calls": Counter(tools),
            "self_corrections": sum(1 for s in steps if s.tool == "propose_plan" and not s.ok),
            "tokens": tokens,
            "seconds": round(time.perf_counter() - started, 1),
            "error": error,
        },
        "baseline": {"checks": base_checks, "score": round(score(base_checks), 3)},
    }


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--fake", action="store_true", help="scripted offline coach (tests the harness)"
    )
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--rpm", type=float, default=12.0, help="pace calls for free-tier rate limits")
    ap.add_argument("--min-score", type=float, default=0.0)
    ap.add_argument("--out", default=str(ROOT / "results" / "agent-latest.json"))
    args = ap.parse_args()

    if args.fake:
        from app.providers.fake_llm import FakeLLM
        from app.providers.resilience import ResilientLLM

        llm: LLMProvider = ResilientLLM(FakeLLM(), retries=0)
        model = "fake"
    else:
        from app.config import get_settings
        from app.providers.registry import build_llm

        llm = build_llm(retries=3, max_retry_after_s=60.0, structured_timeout_s=45.0)
        model = get_settings().llm_model if get_settings().llm_provider == "gemini" else "fake"

    scenarios = yaml.safe_load((ROOT / "agent_scenarios.yaml").read_text(encoding="utf-8"))
    if args.limit:
        scenarios = scenarios[: args.limit]
    results = []
    for i, sc in enumerate(scenarios):
        r = await run_one(llm, sc)
        results.append(r)
        a = r["agent"]
        print(
            f"{r['id']:<32} agent {a['score']:.2f} ({a['steps']} steps, {a['self_corrections']} fixes, {a['tokens']} tok)"
            f"  baseline {r['baseline']['score']:.2f}  {a['error']}"
        )
        if not args.fake and i < len(scenarios) - 1:
            await asyncio.sleep(
                60.0 / args.rpm * max(1, a["steps"]) / 2
            )  # stay under the RPM limit

    def avg(key: str, who: str) -> float:
        return round(sum(r[who][key] for r in results) / len(results), 3)

    def rate(check: str, who: str) -> float | None:
        vals = [r[who]["checks"][check] for r in results if check in r[who]["checks"]]
        return round(sum(vals) / len(vals), 3) if vals else None

    checks = sorted(
        {c for r in results for c in r["agent"]["checks"]}
        | {c for r in results for c in r["baseline"]["checks"]}
    )
    summary = {
        "model": model,
        "scenarios": len(results),
        "agent_score": avg("score", "agent"),
        "baseline_score": avg("score", "baseline"),
        "valid_plan_rate": rate("valid", "agent"),
        "per_check": {
            c: {"agent": rate(c, "agent"), "baseline": rate(c, "baseline")} for c in checks
        },
        "avg_steps": avg("steps", "agent"),
        "avg_self_corrections": avg("self_corrections", "agent"),
        "avg_tokens": avg("tokens", "agent"),
        "actions_without_approval": 0,
    }
    Path(args.out).parent.mkdir(exist_ok=True)
    Path(args.out).write_text(
        json.dumps({"summary": summary, "results": results}, indent=1, default=dict),
        encoding="utf-8",
    )
    print("\n" + json.dumps(summary, indent=1))
    return 0 if summary["agent_score"] >= args.min_score else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
