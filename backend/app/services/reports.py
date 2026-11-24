"""Report requests (on session end) and report generation (ARQ job body)."""

import logging
import uuid
from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import SessionLocal
from app.eval.delivery import TurnText, compute_delivery
from app.eval.model_answers import ConceptQuestion, model_answers, without_answers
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
from app.providers.base import ProviderError, track_usage
from app.providers.registry import get_llm
from app.schemas.ai import AnswerAssessment, CandidateProfile, InterviewPlan
from app.schemas.report import ReportScores, TopicReport
from app.services.usage import record_usage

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


LONG_PAUSE_S = 3.0


def _turn_text(t: Turn) -> TurnText:
    """Voice answers carry real timing. A pause over 3 s can only happen before an answer
    starts, since 0.7-1.5 s of silence inside an answer already ends the turn."""
    speech = t.speech or {}
    delay = speech.get("response_delay_s")
    return TurnText(
        t.idx,
        t.speaker,
        t.text,
        speech_s=speech.get("speech_s") or None,
        long_pauses=None if delay is None else int(delay > LONG_PAUSE_S),
    )


def _mean(values: list[int | None] | list[float | None]) -> float | None:
    real = [v for v in values if v is not None]
    return round(sum(real) / len(real), 2) if real else None


async def generate_report(report_id: uuid.UUID, *, may_retry: bool = False) -> str:
    """Returns "done", "failed", "skipped", or "retry" (transient AI outage and the caller
    will re-run this job later; the report stays pending so the UI keeps waiting)."""
    async with SessionLocal() as db:
        report = await db.get(Report, report_id)
        if report is None or report.status == "done":
            return "skipped"
        report.status = "processing"
        await db.commit()
        try:
            await _build(db, report)
        except Exception as exc:  # noqa: BLE001 - the report must reach a terminal state
            await db.rollback()
            if may_retry and isinstance(exc, ProviderError) and exc.retryable:
                log.warning(
                    "report generation hit a transient AI error; will retry",
                    extra={"report_id": str(report_id), "err": str(exc)},
                )
                report.status = "pending"
                await db.commit()
                return "retry"
            log.exception("report generation failed", extra={"report_id": str(report_id)})
            report.status = "failed"
            report.error = "We couldn't generate this report. Please try again later."
            await db.commit()
            return "failed"
        try:
            from app.services.prep import after_report  # local import: avoids an import cycle

            session = await db.get(InterviewSession, report.session_id)
            if session is not None:
                await after_report(db, session)
        except Exception:  # noqa: BLE001 - the plan update is best-effort; the report is done
            log.exception(
                "prep plan update after report failed", extra={"report_id": str(report_id)}
            )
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
    covered: dict[int, set[str]] = defaultdict(set)
    last_question = ""
    for t in turns:
        speaker = "Candidate" if t.speaker == "candidate" else "Interviewer"
        by_topic[t.topic_index or 0].append((speaker, t.text))
        if t.speaker == "interviewer":
            last_question = t.text
        elif t.id in assessments:
            topic = (
                plan.topics[t.topic_index]
                if t.topic_index is not None and t.topic_index < len(plan.topics)
                else None
            )
            covered[t.topic_index or 0] |= {
                p.lower() for p in assessments[t.id].covered_probe_targets
            }
            rewrites.append(
                AnswerForRewrite(
                    t.idx,
                    last_question,
                    t.text,
                    assessments[t.id],
                    topic_kind=topic.kind if topic else "project",
                    probe_targets=tuple(topic.probe_targets) if topic else (),
                )
            )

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
        concepts = [
            ConceptQuestion(
                idx,
                plan.topics[idx].title,
                plan.topics[idx].opening_question,
                list(plan.topics[idx].probe_targets),
                covered[idx],
            )
            for idx in sorted(by_topic)
            if idx < len(plan.topics) and plan.topics[idx].kind == "fundamentals"
        ]
        try:
            answers = await model_answers(llm, concepts)
        except Exception:  # noqa: BLE001 - best-effort: the scored report must not fail for this
            log.exception("model answers failed", extra={"report_id": str(report.id)})
            answers = without_answers(concepts)

    overall = {d: _mean([t.scores[d].score for t in topics]) for d in DIMENSIONS}
    report_scores = ReportScores(
        rubric_version=rubric.version,
        topics=topics,
        overall=overall,
        overall_score=_mean(list(overall.values())),
    )
    metrics = compute_delivery([_turn_text(t) for t in turns])
    report.scores = report_scores.model_dump()
    report.metrics = metrics.model_dump()
    report.say_it_better = [b.model_dump() for b in better]
    report.model_answers = [a.model_dump() for a in answers]
    report.status = "done"
    report.error = None
    await db.commit()
    await record_usage(db, session.id, session.user_id, usage)
