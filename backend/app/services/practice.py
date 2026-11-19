"""Practice: re-answer a question from the report and compare against the original (D36).

The new answer goes through the same evidence-checked assessment as a live answer, against
the same topic and probe targets, so "before" and "after" are measured the same way. The
comparison and the coaching line are computed in code, not by the LLM: one LLM call per
attempt, and the verdict can't be talked up by a generous model.
"""

import uuid
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.engine.assessment import assess_answer
from app.errors import AppError, not_found
from app.models import InterviewPlanRow, PracticeAttempt, Report, Turn, TurnAssessment
from app.providers.base import LLMProvider, ProviderError, track_usage
from app.schemas.ai import AnswerAssessment, InterviewPlan, PlanTopic
from app.services.limits import check_rate, require_tokens
from app.services.usage import record_usage

# Higher is better. A practice answer that moves up a level, or covers more of the probe
# targets at the same level, counts as better.
_RANK = {
    "non_answer": 0,
    "off_topic": 0,
    "incorrect": 1,
    "vague": 2,
    "partially_correct": 3,
    "complete": 4,
}
Verdict = Literal["better", "same", "worse"]


class AssessmentView(BaseModel):
    classification: str
    covered: list[str]
    missing: list[str]
    evidence: list[str]


class PracticeOut(BaseModel):
    id: uuid.UUID
    turn_idx: int
    answer: str
    created_at: str
    before: AssessmentView
    after: AssessmentView
    newly_covered: list[str]
    still_missing: list[str]
    verdict: Verdict
    feedback: str


def _view(a: AnswerAssessment) -> AssessmentView:
    return AssessmentView(
        classification=a.classification,
        covered=a.covered_probe_targets,
        missing=a.missing_probe_targets,
        evidence=a.evidence_quotes,
    )


def compare(before: AnswerAssessment, after: AnswerAssessment) -> tuple[Verdict, list[str], str]:
    newly = [t for t in after.covered_probe_targets if t not in before.covered_probe_targets]
    key_before = (_RANK[before.classification], len(before.covered_probe_targets))
    key_after = (_RANK[after.classification], len(after.covered_probe_targets))
    verdict: Verdict = (
        "better" if key_after > key_before else "worse" if key_after < key_before else "same"
    )
    missing = after.missing_probe_targets
    if after.classification in ("off_topic", "non_answer"):
        feedback = "This doesn't answer the question yet. Start by addressing it directly."
    elif verdict == "better" and not missing:
        feedback = "Much stronger: you now cover everything a strong answer needs."
    elif verdict == "better":
        feedback = f"Better. Next, add: {', '.join(missing)}."
    elif verdict == "worse":
        feedback = "Your first answer was stronger. Keep what worked there"
        feedback += f" and add: {', '.join(missing)}." if missing else "."
    elif missing:
        feedback = f"About the same. Try adding: {', '.join(missing)}."
    else:
        feedback = "About the same, and already covers the key points."
    return verdict, newly, feedback


def to_out(attempt: PracticeAttempt, before: AnswerAssessment) -> PracticeOut:
    after = AnswerAssessment.model_validate(attempt.assessment)
    verdict, newly, feedback = compare(before, after)
    return PracticeOut(
        id=attempt.id,
        turn_idx=attempt.turn_idx,
        answer=attempt.answer,
        created_at=attempt.created_at.isoformat(),
        before=_view(before),
        after=_view(after),
        newly_covered=newly,
        still_missing=after.missing_probe_targets,
        verdict=verdict,
        feedback=feedback,
    )


async def _original(
    db: AsyncSession, report: Report, turn_idx: int
) -> tuple[str, PlanTopic, AnswerAssessment]:
    """The question asked, its topic, and the assessment of the original answer."""
    turns = list(
        await db.scalars(
            select(Turn)
            .where(Turn.session_id == report.session_id, Turn.idx <= turn_idx)
            .order_by(Turn.idx)
        )
    )
    turn = turns[-1] if turns and turns[-1].idx == turn_idx else None
    if turn is None or turn.speaker != "candidate":
        raise not_found("Answer")
    row = await db.scalar(select(TurnAssessment).where(TurnAssessment.turn_id == turn.id))
    plan_row = await db.scalar(
        select(InterviewPlanRow).where(InterviewPlanRow.session_id == report.session_id)
    )
    plan = InterviewPlan.model_validate(plan_row.plan) if plan_row else InterviewPlan(topics=[])
    idx = turn.topic_index
    if row is None or idx is None or not 0 <= idx < len(plan.topics):
        raise AppError(409, "not_practisable", "This answer can't be practised")
    question = next((t.text for t in reversed(turns) if t.speaker == "interviewer"), "")
    return question, plan.topics[idx], AnswerAssessment.model_validate(row.assessment)


async def practise(
    db: AsyncSession, llm: LLMProvider, report: Report, turn_idx: int, answer: str
) -> PracticeOut:
    s = get_settings()
    await check_rate("practice", report.user_id, s.practice_per_hour, 3600)
    await require_tokens(report.user_id)
    question, topic, before = await _original(db, report, turn_idx)
    try:
        with track_usage() as usage:
            after = await assess_answer(llm, topic, question, answer)
    except ProviderError as exc:
        raise AppError(
            503, "ai_unavailable", "The AI service is busy right now. Please try again shortly."
        ) from exc
    attempt = PracticeAttempt(
        report_id=report.id,
        user_id=report.user_id,
        turn_idx=turn_idx,
        answer=answer,
        assessment=after.model_dump(),
    )
    db.add(attempt)
    await db.commit()
    await db.refresh(attempt)
    await record_usage(db, report.session_id, report.user_id, usage)
    from app.services.prep import after_practice  # local import: avoids an import cycle

    await after_practice(db, report.user_id, report.id, turn_idx)
    return to_out(attempt, before)


async def list_attempts(db: AsyncSession, report: Report) -> list[PracticeOut]:
    attempts = list(
        await db.scalars(
            select(PracticeAttempt)
            .where(PracticeAttempt.report_id == report.id)
            .order_by(PracticeAttempt.created_at)
        )
    )
    originals: dict[int, AnswerAssessment] = {}
    out = []
    for a in attempts:
        if a.turn_idx not in originals:
            _, _, originals[a.turn_idx] = await _original(db, report, a.turn_idx)
        out.append(to_out(a, originals[a.turn_idx]))
    return out
