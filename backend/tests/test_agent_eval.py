"""The agent eval harness grades plans correctly (eval/run_agent_eval.py, D40)."""

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import yaml

from app.providers.fake_llm import FakeLLM
from app.providers.resilience import ResilientLLM

EVAL = Path(__file__).resolve().parents[2] / "eval"


def load_eval() -> ModuleType:
    spec = importlib.util.spec_from_file_location("run_agent_eval", EVAL / "run_agent_eval.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["run_agent_eval"] = module
    spec.loader.exec_module(module)
    return module


async def test_harness_runs_the_real_tools_over_fixtures_and_grades_both_planners() -> None:
    ev = load_eval()
    scenarios = {
        s["id"]: s
        for s in yaml.safe_load((EVAL / "agent_scenarios.yaml").read_text(encoding="utf-8"))
    }
    r = await ev.run_one(ResilientLLM(FakeLLM(), retries=0), scenarios["weak-os-and-metrics"])
    agent, base = r["agent"], r["baseline"]
    assert agent["checks"]["valid"] and agent["checks"]["evidence_first"]
    assert agent["tool_calls"]["propose_plan"] == 1 and agent["tokens"] > 0
    # The scripted coach always picks DBMS, so it misses the weak OS subject; the baseline doesn't.
    assert agent["checks"]["targets_weak"] is False and base["checks"]["targets_weak"] is True
    assert base["checks"]["practises_weak"] and base["checks"]["final_mock"]


def test_grading_catches_rescheduled_practice_and_project_interviews() -> None:
    from datetime import timedelta

    from app.agent.prep.schemas import DayProposal, PlanProposal, TaskProposal

    ev = load_eval()
    day = ev.TODAY
    plan = PlanProposal(
        summary="s",
        days=[
            DayProposal(
                date=day,
                focus="f",
                tasks=[
                    TaskProposal(
                        kind="practice", title="p", why="w", minutes=5, report_id="r0", turn_idx=1
                    ),
                    TaskProposal(
                        kind="interview",
                        title="i",
                        why="w",
                        minutes=20,
                        interview_type="project_deep_dive",
                    ),
                ],
            )
        ],
    )
    sc = {
        "id": "x",
        "goal": {"days": 1, "focus": ["cs"], "minutes_per_day": 30},
        "expect": {"not_practise": [[0, 1]], "no_projects": True, "final_mock": True},
    }
    checks = ev.grade(plan, sc)
    assert checks == {
        "valid": True,
        "skips_practised": False,
        "respects_profile": False,
        "final_mock": True,
    }
    assert ev.grade(None, sc) == {"valid": False}
    assert ev.goal_for(sc).interview_date == day + timedelta(days=1)
