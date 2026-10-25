"""Per-answer assessment with evidence validation (spec 7.2).

The model must back its classification with exact quotes from the answer. If any quote
is not a real substring of the transcript, the assessment is rejected and requested again.
If it is still invalid after the retries, the fabricated quotes are dropped and confidence
is lowered: fabricated evidence is never stored.
"""

import re

from app.engine.prompts import assessment_messages
from app.providers.base import LLMProvider
from app.schemas.ai import AnswerAssessment, PlanTopic

MAX_ATTEMPTS = 2
_WS = re.compile(r"\s+")


def normalize(text: str) -> str:
    """Case- and whitespace-insensitive form. Wording must still match exactly."""
    return _WS.sub(" ", text).strip().lower()


def invalid_quotes(assessment: AnswerAssessment, answer: str) -> list[str]:
    haystack = normalize(answer)
    return [q for q in assessment.evidence_quotes if normalize(q.strip("\"'")) not in haystack]


def _reconcile_targets(a: AnswerAssessment, targets: list[str]) -> AnswerAssessment:
    """Keep only real probe targets and derive `missing` deterministically from `covered`."""
    by_norm = {normalize(t): t for t in targets}
    covered = list(
        dict.fromkeys(by_norm[n] for n in map(normalize, a.covered_probe_targets) if n in by_norm)
    )
    missing = [t for t in targets if t not in covered]
    return a.model_copy(update={"covered_probe_targets": covered, "missing_probe_targets": missing})


async def assess_answer(
    llm: LLMProvider, topic: PlanTopic, question: str, answer: str
) -> AnswerAssessment:
    if not answer.strip():
        return AnswerAssessment(
            classification="non_answer",
            missing_probe_targets=list(topic.probe_targets),
            confidence=1.0,
        )
    messages = assessment_messages(topic, question, answer)
    assessment: AnswerAssessment | None = None
    for _ in range(MAX_ATTEMPTS):
        assessment = await llm.structured(messages, AnswerAssessment)
        if not invalid_quotes(assessment, answer):
            return _reconcile_targets(assessment, topic.probe_targets)
    assert assessment is not None
    bad = set(invalid_quotes(assessment, answer))
    cleaned = assessment.model_copy(
        update={
            "evidence_quotes": [q for q in assessment.evidence_quotes if q not in bad],
            "confidence": min(assessment.confidence, 0.3),
        }
    )
    return _reconcile_targets(cleaned, topic.probe_targets)
