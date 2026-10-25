"""Report requests (on session end) and report generation (ARQ job body)."""

import logging
import uuid
from collections import defaultdict

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import SessionLocal
from app.eval.delivery import TurnText, compute_delivery
from app.eval.rubric import DIMENSIONS, load_rubric
from app.eval.say_it_better import AnswerForRewrite, say_it_better
from app.eval.scoring import score_topic
from app.jobs.queue import enqueue
from app.models import (
    CandidateProfile as ProfileRow,
)
from app.models import (
    InterviewPlanRow,
    InterviewSession,
    Report,
    Turn,
    TurnAssessment,
)
from app.providers.base import track_usage
from app.providers.registry import get_llm
from app.schemas.ai import AnswerAssessment, CandidateProfile, InterviewPlan
from app.schemas.report import ReportScores, TopicReport

log = logging.getLogger(__name__)


async def request_report(
    db: AsyncSession, session: InterviewSession, retry: bool = False
) -> Report:
    """Create the report row (idempotent: one per session) and enqueue its generation.

    The job id is deterministic so duplicate end-of-session events enqueue only once. A retry
    needs a fresh id: ARQ keeps finished-job results for a while and silently ignores a job
    whose id it has already seen.
    """
    report = await db.scalar(select(Report).where(Report.session_id == session.id))
    if report is None:
        report = Report(session_id=session.id, user_id=session.user_id, status="pending")
        db.add(report)
        try:
            await db.commit()
        except IntegrityError:  # a concurrent request created it first
            await db.rollback()
            report = await db.scalar(select(Report).where(Report.session_id == session.id))
            assert report is not None
    job_id = f"generate_report:{report.id}"
    if retry:
        job_id += f":retry-{uuid.uuid4().hex[:8]}"
    await enqueue("generate_report", str(report.id), job_id=job_id)
    return report


def _mean(values: list[int | None] | list[float | None]) -> float | None:
    real = [v for v in values if v is not None]
    return round(sum(real) / len(real), 2) if real else None


async def generate_report(report_id: uuid.UUID) -> str:
    async with SessionLocal() as db:
        report = await db.get(Report, report_id)
        if report is None or report.status == "done":
            return "skipped"
        report.status = "processing"
        await db.commit()
        try:
            await _build(db, report)
        except Exception:  # noqa: BLE001 - the report must reach a terminal state
            log.exception("report generation failed", extra={"report_id": str(report_id)})
            await db.rollback()
            report.status = "failed"
            report.error = "We couldn't generate this report. Please try again later."
            await db.commit()
            return "failed"
        return "done"


async def _build(db: AsyncSession, report: Report) -> None:
    session = await db.get(InterviewSession, report.session_id)
    assert session is not None
    plan_row = await db.scalar(
        select(InterviewPlanRow).where(InterviewPlanRow.session_id == session.id)
    )
    profile_row = await db.get(ProfileRow, session.profile_id)
    assert plan_row is not None and profile_row is not None
    plan = InterviewPlan.model_validate(plan_row.plan)
    profile = CandidateProfile.model_validate(profile_row.data)
    turns = list(
        await db.scalars(select(Turn).where(Turn.session_id == session.id).order_by(Turn.idx))
    )
    assessments = {
        a.turn_id: AnswerAssessment.model_validate(a.assessment)
        for a in await db.scalars(
            select(TurnAssessment).where(TurnAssessment.turn_id.in_([t.id for t in turns]))
        )
    }

    by_topic: dict[int, list[tuple[str, str]]] = defaultdict(list)
    rewrites: list[AnswerForRewrite] = []
    last_question = ""
    for t in turns:
        speaker = "Candidate" if t.speaker == "candidate" else "Interviewer"
        by_topic[t.topic_index or 0].append((speaker, t.text))
        if t.speaker == "interviewer":
            last_question = t.text
        elif t.id in assessments:
            rewrites.append(AnswerForRewrite(t.idx, last_question, t.text, assessments[t.id]))

    llm = get_llm()
    rubric = load_rubric()
    with track_usage() as usage:
        topics: list[TopicReport] = []
        for idx, transcript in sorted(by_topic.items()):
            if idx >= len(plan.topics) or not any(s == "Candidate" for s, _ in transcript):
                continue
            topic = plan.topics[idx]
            scores = await score_topic(llm, rubric, topic, transcript)
            topics.append(
                TopicReport(topic_index=idx, title=topic.title, kind=topic.kind, scores=scores)
            )
        better = await say_it_better(llm, rewrites, profile)

    overall = {d: _mean([t.scores[d].score for t in topics]) for d in DIMENSIONS}
    report_scores = ReportScores(
        rubric_version=rubric.version,
        topics=topics,
        overall=overall,
        overall_score=_mean(list(overall.values())),
    )
    metrics = compute_delivery([TurnText(t.idx, t.speaker, t.text) for t in turns])
    report.scores = report_scores.model_dump()
    report.metrics = metrics.model_dump()
    report.say_it_better = [b.model_dump() for b in better]
    report.status = "done"
    report.error = None
    await db.execute(
        update(InterviewSession)
        .where(InterviewSession.id == session.id)
        .values(llm_tokens_used=InterviewSession.llm_tokens_used + usage.total)
    )
    await db.commit()
