"""Per-topic rubric scoring (LLM-as-judge) with evidence validation.

Same principle as answer assessment: every quote must be a real substring of what the
candidate said on that topic. Invalid quotes trigger one retry. A dimension that still has
no valid evidence gets score=None ("not enough evidence") instead of an unsupported number.
"""

from app.engine.assessment import normalize
from app.engine.prompts import topic_scoring_messages
from app.eval.rubric import DIMENSIONS, Rubric, applies
from app.providers.base import LLMProvider
from app.schemas.ai import PlanTopic
from app.schemas.report import DimensionJudgement, ScoredDimension, TopicJudgement

MAX_ATTEMPTS = 2


def _valid_quotes(j: DimensionJudgement, candidate_text: str) -> list[str]:
    hay = normalize(candidate_text)
    return [q for q in j.evidence_quotes if q.strip() and normalize(q.strip("\"'")) in hay]


def _all_quotes_valid(t: TopicJudgement, candidate_text: str, kind: str) -> bool:
    return all(
        len(_valid_quotes(getattr(t, d), candidate_text)) == len(getattr(t, d).evidence_quotes)
        for d in DIMENSIONS
        if applies(d, kind)
    )


async def score_topic(
    llm: LLMProvider, rubric: Rubric, topic: PlanTopic, transcript: list[tuple[str, str]]
) -> dict[str, ScoredDimension]:
    candidate_text = "\n".join(text for speaker, text in transcript if speaker == "Candidate")
    messages = topic_scoring_messages(rubric.as_prompt(), topic, transcript)
    judgement: TopicJudgement | None = None
    for _ in range(MAX_ATTEMPTS):
        judgement = await llm.structured(messages, TopicJudgement, temperature=0.0)
        if _all_quotes_valid(judgement, candidate_text, topic.kind):
            break
    assert judgement is not None
    scores: dict[str, ScoredDimension] = {}
    for d in DIMENSIONS:
        if not applies(d, topic.kind):
            scores[d] = ScoredDimension(
                score=None,
                evidence=[],
                justification="Not applicable to concept questions.",
                applicable=False,
            )
            continue
        j: DimensionJudgement = getattr(judgement, d)
        evidence = _valid_quotes(j, candidate_text)
        scores[d] = ScoredDimension(
            score=j.score if evidence else None,
            evidence=evidence,
            justification=j.justification if evidence else "Not enough evidence to score.",
        )
    return scores
