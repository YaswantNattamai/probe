"""The coach's tools (D40). Read tools return evidence; propose_plan is the only way the agent
changes anything, and it only creates a proposal that code validates (and, for updates, the
user approves). Starting interviews or rooms is always the user's click, never the agent's."""

import re
from collections import Counter
from dataclasses import dataclass, field
from math import log
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.agent.loop import Budget, Tool, ToolError
from app.agent.prep.data import PrepData, progress_summary
from app.agent.prep.plan import check_proposal
from app.agent.prep.schemas import Goal, PlanProposal
from app.engine.cs_bank import Subject, load_bank

Mode = Literal["create", "replan", "chat"]

# Per run: enough to gather evidence and fix a rejected plan twice, not enough to wander.
BUDGET = Budget(max_steps=8, max_calls_per_tool=3, max_tokens=80_000, deadline_s=240)


@dataclass
class CoachContext:
    data: PrepData
    goal: Goal
    mode: Mode
    current_plan: dict[str, Any] | None = None
    proposal: PlanProposal | None = None  # set when propose_plan accepts
    facts: dict[str, Any] = field(default_factory=dict)  # for check_proposal


class NoArgs(BaseModel):
    pass


class RecentArgs(BaseModel):
    limit: int = Field(default=3, ge=1, le=6)


class WeakArgs(BaseModel):
    limit: int = Field(default=5, ge=1, le=8)


class SearchArgs(BaseModel):
    subject: Subject | None = None
    level: int | None = Field(default=None, ge=1, le=3, description="1 easy, 2 medium, 3 hard")
    query: str = Field(
        default="", max_length=80, description="Keywords, e.g. 'deadlock' or 'indexing'"
    )
    limit: int = Field(default=6, ge=1, le=10)


class RecallArgs(BaseModel):
    query: str = Field(max_length=80)


class NoteArgs(BaseModel):
    kind: Literal["goal", "weakness", "preference", "progress"]
    text: str = Field(min_length=3, max_length=200)


_WORD = re.compile(r"[a-z0-9+#]+")


def _tokens(text: str) -> list[str]:
    return _WORD.findall(text.lower())


def rank(query: str, docs: list[str]) -> list[int]:
    """Lexical retrieval (BM25-style TF-IDF): indices of docs that match the query, best first.
    No embedding calls, so memory and search cost no API quota."""
    q = set(_tokens(query))
    if not q:
        return list(range(len(docs)))
    toks = [_tokens(d) for d in docs]
    df = Counter(t for doc in toks for t in set(doc))
    n = len(docs)
    scores = []
    for i, doc in enumerate(toks):
        tf = Counter(doc)
        s = sum(
            (tf[t] / (tf[t] + 1.2)) * log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
            for t in q
            if t in tf
        )
        if s > 0:
            scores.append((s, i))
    return [i for _, i in sorted(scores, reverse=True)]


def build_tools(ctx: CoachContext) -> list[Tool]:
    data = ctx.data

    async def get_progress(_: NoArgs) -> dict[str, Any]:
        summary = progress_summary(await data.reports(), await data.missed_targets())
        return summary | {"summary": f"{summary['interviews_completed']} interviews analysed"}

    async def get_profile(_: NoArgs) -> dict[str, Any]:
        p = await data.profile()
        if p is None:
            return {"has_profile": False, "summary": "no profile yet"}
        return {
            "has_profile": True,
            "skills": p.skills[:20],
            "projects": [
                {"name": x.name, "role": x.role, "tech": x.tech_stack[:6]} for x in p.projects[:6]
            ],
            "experience": [x.organization for x in p.experience[:5]],
            "summary": f"{len(p.projects)} projects",
        }

    async def list_recent_interviews(a: RecentArgs) -> dict[str, Any]:
        reports = (await data.reports())[-a.limit :]
        return {
            "interviews": [
                {
                    k: r[k]
                    for k in ("report_id", "date", "interview_type", "overall_score", "topics")
                }
                for r in reversed(reports)
            ],
            "summary": f"{len(reports)} recent interviews",
        }

    async def get_weak_answers(a: WeakArgs) -> dict[str, Any]:
        done = await data.practised()
        items = [
            {
                "report_id": r["report_id"],
                "turn_idx": w["turn_idx"],
                "question": w["question"][:200],
                "missing": w["missing"][:4],
                "practised": (r["report_id"], w["turn_idx"]) in done,
            }
            for r in reversed(await data.reports())
            for w in r["weak_answers"]
        ][: a.limit]
        return {"weak_answers": items, "summary": f"{len(items)} weak answers"}

    async def search_question_bank(a: SearchArgs) -> dict[str, Any]:
        bank = load_bank()
        pool = [
            (key, t)
            for key, s in bank.subjects.items()
            if a.subject is None or key == a.subject
            for t in s.topics
            if a.level is None or t.level == a.level
        ]
        order = rank(a.query, [f"{t.title} {t.question} {' '.join(t.targets)}" for _, t in pool])
        hits = [pool[i] for i in order][: a.limit]
        return {
            "topics": [
                {"title": t.title, "subject": k, "level": t.level, "key_points": t.targets}
                for k, t in hits
            ],
            "summary": f"{len(hits)} topics",
        }

    async def recall_notes(a: RecallArgs) -> dict[str, Any]:
        notes = await data.notes()
        order = rank(a.query, [n["text"] for n in notes])[:5]
        return {"notes": [notes[i] for i in order], "summary": f"{len(order)} notes"}

    async def save_note(a: NoteArgs) -> dict[str, Any]:
        await data.save_note(a.kind, a.text)
        return {"saved": True, "summary": "noted"}

    async def get_plan(_: NoArgs) -> dict[str, Any]:
        if not ctx.current_plan:
            raise ToolError("There is no plan yet.")
        days = ctx.current_plan.get("days", [])
        tasks = [t for d in days for t in d["tasks"]]
        return {
            "summary": f"{sum(t['status'] == 'done' for t in tasks)}/{len(tasks)} tasks done",
            "plan_summary": ctx.current_plan.get("summary", ""),
            "days": [
                {
                    "date": d["date"],
                    "focus": d["focus"],
                    "tasks": [
                        {
                            "kind": t["kind"],
                            "title": t["title"],
                            "minutes": t["minutes"],
                            "status": t["status"],
                        }
                        for t in d["tasks"]
                    ],
                }
                for d in days
            ],
        }

    async def propose_plan(p: PlanProposal) -> dict[str, Any]:
        errors = check_proposal(p, ctx.goal, ctx.facts)
        if errors:
            return {"accepted": False, "errors": errors}
        ctx.proposal = p
        note = "Saved." if ctx.mode == "create" else "Shown to the candidate for approval."
        return {"accepted": True, "summary": note}

    read = [
        Tool(
            "get_progress",
            "Scores per skill and per CS subject, the trend, the weakest areas and the "
            "points interviewers most often had to ask about.",
            NoArgs,
            get_progress,
            "Checking your scores",
        ),
        Tool(
            "get_profile",
            "The candidate's skills, projects and experience.",
            NoArgs,
            get_profile,
            "Reading your profile",
        ),
        Tool(
            "list_recent_interviews",
            "Recent interviews with per-topic scores.",
            RecentArgs,
            list_recent_interviews,
            "Reviewing your recent interviews",
        ),
        Tool(
            "get_weak_answers",
            "Answers from past reports that were missing key points, with their "
            "report_id and turn_idx (use these for practice tasks).",
            WeakArgs,
            get_weak_answers,
            "Finding your weakest answers",
        ),
        Tool(
            "search_question_bank",
            "Search the CS fundamentals question bank (DBMS, OS, networks, DSA, "
            "OOP) by subject, level and keywords. Returns exact topic titles.",
            SearchArgs,
            search_question_bank,
            "Searching the question bank",
        ),
        Tool(
            "recall_notes",
            "Search your saved notes about this candidate (goals, weaknesses, "
            "preferences) from earlier sessions.",
            RecallArgs,
            recall_notes,
            "Recalling earlier notes",
        ),
        Tool(
            "save_note",
            "Save a short durable fact about the candidate for future sessions.",
            NoteArgs,
            save_note,
            "Saving a note",
        ),
    ]
    if ctx.current_plan:
        read.append(
            Tool(
                "get_plan",
                "The current plan with each task's status.",
                NoArgs,
                get_plan,
                "Reading your current plan",
            )
        )
    return [
        *read,
        Tool(
            "propose_plan",
            "Submit the day-by-day plan. It is checked: if it returns errors, fix them "
            "and call it again.",
            PlanProposal,
            propose_plan,
            "Drafting your plan",
            terminal=ctx.mode != "chat",
        ),
    ]
