"""What the coach's tools can read: a small interface with a database implementation.

Tools depend on `PrepData`, not on the database, so the agent evaluation can run the exact same
tools over fixture data (eval/run_agent_eval.py). Every query is scoped to one user id that the
server supplies; the model never chooses whose data it reads.
"""

import uuid
from collections import Counter, defaultdict
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.eval.rubric import DIMENSIONS
from app.models import (
    AgentNote,
    InterviewSession,
    PracticeAttempt,
    Report,
    Turn,
    TurnAssessment,
)
from app.schemas.ai import CandidateProfile
from app.services.profiles import latest_profile


class PrepData(Protocol):
    async def profile(self) -> CandidateProfile | None: ...
    async def reports(self) -> list[dict[str, Any]]: ...
    async def missed_targets(self) -> Counter[str]: ...
    async def practised(self) -> set[tuple[str, int]]: ...
    async def notes(self) -> list[dict[str, str]]: ...
    async def save_note(self, kind: str, text: str) -> None: ...


def mean(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 2) if values else None


class DbPrepData:
    def __init__(self, db: AsyncSession, user_id: uuid.UUID) -> None:
        self.db = db
        self.user_id = user_id

    async def profile(self) -> CandidateProfile | None:
        row = await latest_profile(self.db, self.user_id)
        return CandidateProfile.model_validate(row.data) if row else None

    async def reports(self) -> list[dict[str, Any]]:
        """Finished reports, oldest first, with what the tools need."""
        rows = await self.db.execute(
            select(Report, InterviewSession)
            .join(InterviewSession, InterviewSession.id == Report.session_id)
            .where(Report.user_id == self.user_id, Report.status == "done")
            .order_by(InterviewSession.created_at)
        )
        out = []
        for report, session in rows.all():
            scores = report.scores or {}
            out.append(
                {
                    "report_id": str(report.id),
                    "session_id": str(session.id),
                    "date": session.created_at.date().isoformat(),
                    "interview_type": session.interview_type,
                    "overall_score": scores.get("overall_score"),
                    "overall": scores.get("overall", {}),
                    "topics": [
                        {
                            "title": t["title"],
                            "kind": t["kind"],
                            "scores": {
                                d: s.get("score")
                                for d, s in t["scores"].items()
                                if s.get("applicable", True)
                            },
                        }
                        for t in scores.get("topics", [])
                    ],
                    "weak_answers": [
                        {
                            "turn_idx": i["turn_idx"],
                            "question": i["question"],
                            "missing": i["missing"],
                        }
                        for i in (report.say_it_better or [])
                    ],
                }
            )
        return out

    async def missed_targets(self) -> Counter[str]:
        rows = await self.db.scalars(
            select(TurnAssessment.assessment)
            .join(Turn, Turn.id == TurnAssessment.turn_id)
            .join(InterviewSession, InterviewSession.id == Turn.session_id)
            .where(InterviewSession.user_id == self.user_id)
        )
        return Counter(t for a in rows for t in a.get("missing_probe_targets", []))

    async def practised(self) -> set[tuple[str, int]]:
        rows = await self.db.execute(
            select(PracticeAttempt.report_id, PracticeAttempt.turn_idx).where(
                PracticeAttempt.user_id == self.user_id
            )
        )
        return {(str(r), int(t)) for r, t in rows.all()}

    async def notes(self) -> list[dict[str, str]]:
        rows = await self.db.scalars(
            select(AgentNote)
            .where(AgentNote.user_id == self.user_id)
            .order_by(AgentNote.created_at.desc())
            .limit(200)
        )
        return [
            {"kind": n.kind, "text": n.text, "date": n.created_at.date().isoformat()} for n in rows
        ]

    async def save_note(self, kind: str, text: str) -> None:
        self.db.add(AgentNote(user_id=self.user_id, kind=kind, text=text))
        await self.db.flush()


def progress_summary(reports: list[dict[str, Any]], missed: Counter[str]) -> dict[str, Any]:
    """Averages per skill and per CS subject, trend, weakest areas: computed in code, not by
    the model, so the numbers the coach cites are always right."""
    per_dim: dict[str, list[float]] = defaultdict(list)
    per_subject: dict[str, list[float]] = defaultdict(list)
    for r in reports:
        for d in DIMENSIONS:
            v = r["overall"].get(d)
            if v is not None:
                per_dim[d].append(v)
        for t in r["topics"]:
            if ":" in t["title"]:  # CS fundamentals topics are "Subject: topic"
                vals = [v for v in t["scores"].values() if v is not None]
                if vals:
                    per_subject[t["title"].split(":", 1)[0].strip()].append(sum(vals) / len(vals))
    dims = {d: mean(v) for d, v in per_dim.items()}
    subjects = {s: mean(v) for s, v in per_subject.items()}
    overall = [r["overall_score"] for r in reports if r["overall_score"] is not None]
    return {
        "interviews_completed": len(reports),
        "skill_averages": dims,
        "weakest_skills": sorted(
            (d for d in dims if dims[d] is not None), key=lambda d: dims[d] or 0
        )[:3],
        "cs_subject_averages": subjects,
        "weakest_cs_subjects": sorted(subjects, key=lambda s: subjects[s] or 0)[:3],
        "overall_scores_oldest_first": overall[-8:],
        "most_missed_points": [t for t, _ in missed.most_common(5)],
    }
