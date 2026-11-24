"""Checking, storing and falling back for prep plans.

check_proposal: the deterministic guard between the model and the database. The agent's
plan is only accepted if every date, time budget, topic and reference is real; otherwise the
errors go back to the agent, which fixes them (self-correction).

baseline_plan: a rule-based planner. It is the fallback when the AI is unavailable (so
creating a plan never fails), and the baseline the agent is measured against in evals.
"""

import uuid
from datetime import date, timedelta
from typing import Any

from app.agent.prep.schemas import DayProposal, Goal, PlanProposal, TaskProposal
from app.engine.cs_bank import SUBJECTS, load_bank, topics_by_title
from app.engine.plan import max_topics_for

MAX_DAYS = 21
CAPACITY_SLACK = 1.25

# Classic problems for DSA practice rooms (rule-based fallback only; the agent writes its own).
_DSA_PROBLEMS = [
    (
        "Two Sum",
        "Given an array of integers nums and an integer target, return the indices of the two "
        "numbers that add up to target. Each input has exactly one solution.\n\nExample: nums = [2, 7, 11, 15], "  # noqa: E501 - problem text
        "target = 9 -> [0, 1]\n\nFollow-up: can you do it in one pass?",
    ),
    (
        "Valid Parentheses",
        "Given a string containing only ()[]{} decide whether it is valid: every "
        'opening bracket is closed by the same type, in the correct order.\n\nExample: "([]{})" -> true, '  # noqa: E501 - problem text
        '"(]" -> false',
    ),
    (
        "Merge Intervals",
        "Given a list of intervals [start, end], merge all overlapping intervals.\n\n"
        "Example: [[1,3],[2,6],[8,10]] -> [[1,6],[8,10]]\n\nWhat is the time complexity?",
    ),
    (
        "Number of Islands",
        "Given a grid of '1' (land) and '0' (water), count the islands (land connected "
        "horizontally or vertically).\n\nDiscuss BFS vs DFS and the space used.",
    ),
    (
        "LRU Cache",
        "Design a cache with get(key) and put(key, value) in O(1), evicting the least recently "
        "used item when full.\n\nWhich data structures do you combine, and why?",
    ),
]


def plan_window(goal: Goal) -> list[date]:
    """Days the plan may use: today up to the day before the interview (or the day itself if
    it's today), at most MAX_DAYS."""
    last = max(goal.today, goal.interview_date - timedelta(days=1))
    n = min(MAX_DAYS, (last - goal.today).days + 1)
    return [goal.today + timedelta(days=i) for i in range(n)]


def check_proposal(p: PlanProposal, goal: Goal, facts: dict[str, Any]) -> list[str]:
    """Every rule the plan must satisfy. Empty list = accepted."""
    errors: list[str] = []
    window = plan_window(goal)
    dates = [d.date for d in p.days]
    if len(set(dates)) != len(dates):
        errors.append("Each date may appear only once.")
    if dates != sorted(dates):
        errors.append("Days must be in date order.")
    outside = [d.isoformat() for d in dates if d < window[0] or d > window[-1]]
    if outside:
        errors.append(
            f"Dates must be between {window[0]} and {window[-1]}; got {', '.join(outside[:3])}."
        )
    budget = goal.minutes_per_day * CAPACITY_SLACK
    for day in p.days:
        total = sum(t.minutes for t in day.tasks)
        if total > budget:
            errors.append(
                f"{day.date}: {total} minutes planned, "
                f"but the daily budget is {goal.minutes_per_day}."
            )
        for t in day.tasks:
            errors += [f"{day.date} '{t.title}': {e}" for e in _check_task(t, facts)]
    return errors[:12]


def _check_task(t: TaskProposal, facts: dict[str, Any]) -> list[str]:
    errs: list[str] = []
    if t.kind == "interview":
        if t.interview_type is None:
            return ["interview tasks need interview_type."]
        if t.minutes > 45:
            errs.append("interviews last at most 45 minutes.")
        if t.interview_type in ("project_deep_dive", "mixed") and not facts["has_projects"]:
            errs.append("the profile has no projects, so use cs_fundamentals or behavioural.")
        if t.topics:
            try:
                topics_by_title(t.topics)
            except KeyError as exc:
                errs.append(
                    f"unknown topic {exc.args[0]!r}: use titles exactly as "
                    "search_question_bank returns them."
                )
            cap = (
                max_topics_for(t.minutes * 60)
                if t.interview_type == "cs_fundamentals"
                else max(1, max_topics_for(t.minutes * 60) - 2)
            )
            if len(t.topics) > cap:
                errs.append(f"a {t.minutes}-minute interview fits at most {cap} topics.")
            if t.interview_type not in ("cs_fundamentals", "mixed"):
                errs.append("topics only apply to cs_fundamentals or mixed interviews.")
    elif t.kind == "practice":
        if t.report_id is None or t.turn_idx is None:
            errs.append("practice tasks need report_id and turn_idx from get_weak_answers.")
        elif (t.report_id, t.turn_idx) not in facts["weak_answers"]:
            errs.append(
                "that report_id/turn_idx is not one of the weak answers from get_weak_answers."
            )
    elif t.kind == "room":
        if not t.room_problem or len(t.room_problem.strip()) < 30:
            errs.append("room tasks need a room_problem: the full problem statement.")
    elif t.kind == "review" and t.report_id is not None and t.report_id not in facts["report_ids"]:
        errs.append("that report_id does not exist.")
    return errs


def to_plan_doc(
    p: PlanProposal, source: str, previous: dict[str, Any] | None, today: date
) -> dict[str, Any]:
    """Stored form: every task gets an id and a status. Past days of the previous plan are kept
    as history; tasks that already started or finished keep their status and links."""
    old_tasks = {
        (d["date"], t["kind"], t["title"]): t
        for d in (previous or {}).get("days", [])
        for t in d["tasks"]
    }
    past = [d for d in (previous or {}).get("days", []) if d["date"] < today.isoformat()]
    days = []
    for day in p.days:
        tasks = []
        for t in day.tasks:
            kept = old_tasks.get((day.date.isoformat(), t.kind, t.title), {})
            tasks.append(
                {
                    "id": kept.get("id") or uuid.uuid4().hex[:10],
                    "kind": t.kind,
                    "title": t.title,
                    "why": t.why,
                    "minutes": t.minutes,
                    "params": t.model_dump(
                        exclude={"kind", "title", "why", "minutes"}, exclude_none=True
                    ),
                    "status": kept.get("status", "todo"),
                    "session_id": kept.get("session_id"),
                    "room_id": kept.get("room_id"),
                }
            )
        days.append({"date": day.date.isoformat(), "focus": day.focus, "tasks": tasks})
    return {"summary": p.summary, "changes": list(p.changes), "source": source, "days": past + days}


def baseline_plan(
    goal: Goal, progress: dict[str, Any], weak_answers: list[dict[str, Any]], has_projects: bool
) -> PlanProposal:
    """Rule-based plan: weakest areas first, weak answers re-practised early, a full mock the day
    before. No AI involved."""
    window = plan_window(goal)
    weak_subjects = [s.lower() for s in progress.get("weakest_cs_subjects", [])]
    # Weakest subjects first (in order of weakness), then the rest for breadth.
    weakest = [
        k
        for w in weak_subjects
        for k in SUBJECTS
        if k == w or load_bank().subjects[k].label.lower().startswith(w)
    ]
    subject_keys = list(dict.fromkeys(weakest)) + [k for k in SUBJECTS if k not in weakest]
    focus = list(goal.focus) or ["cs"]
    if "projects" in focus and not has_projects:
        focus = [f for f in focus if f != "projects"] or ["cs"]
    practice = [a for a in weak_answers if not a.get("practised")][:3]
    days: list[DayProposal] = []
    cs_days = 0  # rotate subjects per CS day, not per calendar day
    for i, day in enumerate(window):
        budget = goal.minutes_per_day
        tasks: list[TaskProposal] = []
        if i == len(window) - 1:  # the last day (even if it's the only one): a full mock
            kind = "mixed" if has_projects else "cs_fundamentals"
            tasks.append(
                TaskProposal(
                    kind="interview",
                    title="Full mock interview",
                    why="A dress rehearsal the day before your interview.",
                    minutes=min(30, max(10, budget)),
                    interview_type=kind,
                    difficulty="hard",
                )
            )
        else:
            area = focus[i % len(focus)]
            minutes = min(15, max(5, budget))
            if area == "cs":
                subj = subject_keys[cs_days % len(subject_keys)]
                cs_days += 1
                tasks.append(
                    TaskProposal(
                        kind="interview",
                        title=f"{load_bank().subjects[subj].label} mock",
                        minutes=minutes,
                        why="Your weakest CS subject so far."
                        if weak_subjects
                        else "Covers the CS fundamentals you chose.",
                        interview_type="cs_fundamentals",
                        subjects=[subj],
                    )
                )
            elif area == "projects":
                tasks.append(
                    TaskProposal(
                        kind="interview",
                        title="Project deep-dive",
                        minutes=minutes,
                        interview_type="project_deep_dive",
                        why="Practise explaining your own decisions and results.",
                    )
                )
            elif area == "behavioural":
                tasks.append(
                    TaskProposal(
                        kind="interview",
                        title="Behavioural round",
                        minutes=min(10, minutes),
                        interview_type="behavioural",
                        why="STAR answers for teamwork and ownership questions.",
                    )
                )
            else:
                name, problem = _DSA_PROBLEMS[i % len(_DSA_PROBLEMS)]
                tasks.append(
                    TaskProposal(
                        kind="room",
                        title=f"DSA: {name}",
                        minutes=min(30, max(10, budget)),
                        why="Coding practice; invite a friend to play interviewer.",
                        room_problem=f"# {name}\n\n{problem}",
                    )
                )
            used = sum(t.minutes for t in tasks)
            if practice and used + 5 <= budget:
                a = practice.pop(0)
                tasks.append(
                    TaskProposal(
                        kind="practice",
                        title="Re-answer a weak answer",
                        minutes=5,
                        why=f"It was missing: {', '.join(a['missing'][:2]) or 'specifics'}.",
                        report_id=a["report_id"],
                        turn_idx=a["turn_idx"],
                    )
                )
        days.append(DayProposal(date=day, focus=tasks[0].title, tasks=tasks))
    weakest_skills = ", ".join(progress.get("weakest_skills", [])[:2])
    summary = (
        "A rule-based plan built from your goal"
        + (f" and your weakest skills ({weakest_skills})." if weakest_skills else ".")
        + " The AI coach will refine it when it is available."
    )
    return PlanProposal(summary=summary, days=days)
