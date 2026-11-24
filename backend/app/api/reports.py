"""Reports, share links, progress history, and account deletion."""

import secrets
import uuid
from collections import Counter
from datetime import datetime

from fastapi import APIRouter, Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.auth import refresh_cookie_path
from app.deps import ACCESS_COOKIE, DB, REFRESH_COOKIE, CurrentUser
from app.errors import AppError, not_found
from app.eval.delivery import DeliveryMetrics
from app.eval.rubric import DIMENSIONS
from app.metrics import FEEDBACK
from app.models import AuditLog, InterviewSession, Report, Turn, TurnAssessment, User
from app.providers.registry import get_llm
from app.redis_client import redis
from app.schemas.report import ModelAnswer, ReportOut, ReportScores, SayItBetterItem
from app.services.practice import PracticeOut, list_attempts, practise
from app.services.reports import request_report
from app.services.storage import get_storage

router = APIRouter(tags=["reports & history"])

WEAKNESS_ADVICE = {
    "clarity": "Your answers can be hard to follow. Lead with the main point, then add detail.",
    "depth": "Your answers stay at the surface. Explain how things work and the trade-offs.",
    "ownership": "You often describe what 'we' did. Say what YOU decided and why.",
    "impact": "You rarely mention impact or metrics. Say who used it and what changed.",
    "structure": "Your answers lack structure. Try problem, then approach, then result.",
}


def _out(r: Report) -> ReportOut:
    return ReportOut(
        id=str(r.id),
        session_id=str(r.session_id),
        status=r.status,
        error=r.error,
        scores=ReportScores.model_validate(r.scores) if r.scores else None,
        metrics=DeliveryMetrics.model_validate(r.metrics) if r.metrics else None,
        say_it_better=[SayItBetterItem.model_validate(i) for i in r.say_it_better]
        if r.say_it_better is not None
        else None,
        model_answers=[ModelAnswer.model_validate(i) for i in r.model_answers]
        if r.model_answers is not None
        else None,
        shared=r.share_token is not None,
        useful=None if r.useful_rating is None else bool(r.useful_rating),
    )


async def _owned_report(db: DB, report_id: uuid.UUID, user_id: uuid.UUID) -> Report:
    r = await db.get(Report, report_id)
    if r is None or r.user_id != user_id:
        raise not_found("Report")
    return r


@router.get("/sessions/{session_id}/report")
async def get_report(session_id: uuid.UUID, user: CurrentUser, db: DB) -> ReportOut:
    r = await db.scalar(
        select(Report).where(Report.session_id == session_id, Report.user_id == user.id)
    )
    if r is None:
        raise not_found("Report")
    return _out(r)


@router.post("/reports/{report_id}/retry", status_code=202)
async def retry_report(report_id: uuid.UUID, user: CurrentUser, db: DB) -> ReportOut:
    r = await _owned_report(db, report_id, user.id)
    if r.status != "failed":
        raise AppError(409, "not_failed", "Only a failed report can be retried")
    session = await db.get(InterviewSession, r.session_id)
    assert session is not None
    r.status, r.error = "pending", None
    await db.commit()
    await request_report(db, session, retry=True)
    return _out(r)


class RatingIn(BaseModel):
    useful: bool
    comment: str | None = Field(default=None, max_length=500)


@router.post("/reports/{report_id}/rating")
async def rate_report(report_id: uuid.UUID, body: RatingIn, user: CurrentUser, db: DB) -> ReportOut:
    """ "Was this feedback useful?" Re-rating overwrites (people change their minds)."""
    r = await _owned_report(db, report_id, user.id)
    if r.status != "done":
        raise AppError(409, "report_not_ready", "Report is not ready yet")
    r.useful_rating, r.useful_comment = int(body.useful), body.comment
    await db.commit()
    FEEDBACK.labels(str(body.useful).lower()).inc()
    return _out(r)


class PracticeIn(BaseModel):
    turn_idx: int = Field(ge=0)
    answer: str = Field(min_length=1, max_length=4000)


@router.post("/reports/{report_id}/practice", status_code=201)
async def practise_answer(
    report_id: uuid.UUID, body: PracticeIn, user: CurrentUser, db: DB
) -> PracticeOut:
    """Re-answer one question from the interview; assessed the same way as the original."""
    r = await _owned_report(db, report_id, user.id)
    if not body.answer.strip():
        raise AppError(422, "empty_answer", "Write or say an answer first")
    return await practise(db, get_llm(), r, body.turn_idx, body.answer.strip())


@router.get("/reports/{report_id}/practice")
async def practice_history(report_id: uuid.UUID, user: CurrentUser, db: DB) -> list[PracticeOut]:
    r = await _owned_report(db, report_id, user.id)
    return await list_attempts(db, r)


class ShareOut(BaseModel):
    token: str


@router.post("/reports/{report_id}/share")
async def share_report(report_id: uuid.UUID, user: CurrentUser, db: DB) -> ShareOut:
    r = await _owned_report(db, report_id, user.id)
    if r.status != "done":
        raise AppError(409, "report_not_ready", "Report is not ready yet")
    if r.share_token is None:
        r.share_token = secrets.token_urlsafe(24)  # 192 bits: unguessable
        db.add(AuditLog(user_id=user.id, action="report.share", details={"report_id": str(r.id)}))
        await db.commit()
    return ShareOut(token=r.share_token)


@router.delete("/reports/{report_id}/share", status_code=204)
async def unshare_report(report_id: uuid.UUID, user: CurrentUser, db: DB) -> None:
    r = await _owned_report(db, report_id, user.id)
    if r.share_token is not None:
        r.share_token = None
        db.add(AuditLog(user_id=user.id, action="report.unshare", details={"report_id": str(r.id)}))
        await db.commit()


@router.get("/shared/{token}")
async def shared_report(token: str, db: DB) -> ReportOut:
    """Public, read-only view of an opted-in report. Revoking the link takes effect immediately."""
    r = await db.scalar(select(Report).where(Report.share_token == token))
    if r is None or r.status != "done":
        raise not_found("Report")
    return _out(r).model_copy(update={"session_id": ""})


# --- progress history ---------------------------------------------------------------------


class HistoryPoint(BaseModel):
    session_id: uuid.UUID
    report_id: uuid.UUID
    date: datetime
    interview_type: str
    overall: dict[str, float | None]
    overall_score: float | None


class Weakness(BaseModel):
    dimension: str
    average: float
    advice: str


class HistoryOut(BaseModel):
    points: list[HistoryPoint]
    weakest: Weakness | None
    most_missed_target: str | None


@router.get("/history")
async def history(user: CurrentUser, db: DB) -> HistoryOut:
    rows = (
        await db.execute(
            select(Report, InterviewSession)
            .join(InterviewSession, InterviewSession.id == Report.session_id)
            .where(Report.user_id == user.id, Report.status == "done")
            .order_by(InterviewSession.created_at)
        )
    ).all()
    points = []
    for report, session in rows:
        scores = ReportScores.model_validate(report.scores)
        points.append(
            HistoryPoint(
                session_id=session.id,
                report_id=report.id,
                date=session.ended_at or session.created_at,
                interview_type=session.interview_type,
                overall=scores.overall,
                overall_score=scores.overall_score,
            )
        )
    averages = {}
    for d in DIMENSIONS:
        vals = [p.overall[d] for p in points if p.overall.get(d) is not None]
        if vals:
            averages[d] = sum(v for v in vals if v is not None) / len(vals)
    weakest = None
    if averages:
        dim = min(averages, key=lambda d: averages[d])
        weakest = Weakness(
            dimension=dim, average=round(averages[dim], 2), advice=WEAKNESS_ADVICE[dim]
        )

    missed: Counter[str] = Counter()
    assessments = await db.scalars(
        select(TurnAssessment.assessment)
        .join(Turn, Turn.id == TurnAssessment.turn_id)
        .join(InterviewSession, InterviewSession.id == Turn.session_id)
        .where(InterviewSession.user_id == user.id)
    )
    for a in assessments:
        missed.update(t.lower() for t in a.get("missing_probe_targets", []))
    return HistoryOut(
        points=points,
        weakest=weakest,
        most_missed_target=missed.most_common(1)[0][0] if missed else None,
    )


# --- account deletion ----------------------------------------------------------------------


@router.delete("/me", status_code=204)
async def delete_account(user: CurrentUser, db: DB, response: Response) -> None:
    """Deletes the account and all its data: rows (via ON DELETE CASCADE), files, live state."""
    session_ids = list(
        await db.scalars(select(InterviewSession.id).where(InterviewSession.user_id == user.id))
    )
    user_id = user.id
    db.add(
        AuditLog(user_id=user_id, action="account.delete", details={"sessions": len(session_ids)})
    )
    await db.delete(await db.get(User, user_id))
    await db.commit()
    await get_storage().delete_user(user_id)
    if session_ids:
        await redis.delete(*[f"probe:session:{sid}:state" for sid in session_ids])
    response.delete_cookie(ACCESS_COOKIE)
    response.delete_cookie(REFRESH_COOKIE, path=refresh_cookie_path())
