"""Model answers for CS fundamentals questions in the report.

Every concept question that was asked gets a short model answer and a key-point checklist,
including questions the candidate skipped or answered with "I don't know" (where a rewrite of
their answer has nothing to work with). Key points are the topic's probe targets: for bank
questions they are curated, so the checklist itself never depends on the LLM. Which points
were covered comes from the live assessments. One batched LLM call writes all the answers;
anything it returns for a question that wasn't asked is ignored, and questions it skipped get
one retry. Project questions are excluded: only the candidate knows the facts of their work.
"""

import re
from dataclasses import dataclass, field

from app.engine.prompts import model_answers_messages
from app.providers.base import LLMProvider
from app.schemas.report import KeyPoint, ModelAnswer, ModelAnswersDraft

MAX_CHARS = 1200  # ~60 s of speech; longer drafts are cut at a sentence boundary
_MARKDOWN_RE = re.compile(r"(\*\*|__|`|^#+\s*|^\s*[-*•]\s+|^\s*\d+[.)]\s+)", re.MULTILINE)


@dataclass
class ConceptQuestion:
    topic_index: int
    title: str
    question: str
    key_points: list[str]
    covered: set[str] = field(default_factory=set)  # lower-cased covered probe targets


def clean(text: str) -> str:
    """Spoken plain text: strip markdown and list markers, collapse whitespace, cap the length."""
    text = " ".join(_MARKDOWN_RE.sub("", text).split())
    if len(text) <= MAX_CHARS:
        return text
    cut = text[:MAX_CHARS]
    end = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
    return cut[: end + 1] if end > 0 else cut.rsplit(" ", 1)[0] + "…"


async def _draft(llm: LLMProvider, questions: list[ConceptQuestion]) -> dict[int, str]:
    payload = [
        {"topic_index": q.topic_index, "question": q.question, "key_points": q.key_points}
        for q in questions
    ]
    draft = await llm.structured(
        model_answers_messages(payload), ModelAnswersDraft, temperature=0.3
    )
    wanted = {q.topic_index for q in questions}
    out: dict[int, str] = {}
    for a in draft.answers:
        text = clean(a.model_answer)
        if a.topic_index in wanted and a.topic_index not in out and text:
            out[a.topic_index] = text
    return out


async def model_answers(llm: LLMProvider, questions: list[ConceptQuestion]) -> list[ModelAnswer]:
    if not questions:
        return []
    answers = await _draft(llm, questions)
    missing = [q for q in questions if q.topic_index not in answers]
    if missing:
        answers |= await _draft(llm, missing)
    return [_entry(q, answers.get(q.topic_index)) for q in questions]


def without_answers(questions: list[ConceptQuestion]) -> list[ModelAnswer]:
    """Fallback when the AI is unavailable: the checklist still shows, without the text."""
    return [_entry(q, None) for q in questions]


def _entry(q: ConceptQuestion, text: str | None) -> ModelAnswer:
    return ModelAnswer(
        topic_index=q.topic_index,
        title=q.title,
        question=q.question,
        key_points=[KeyPoint(point=p, covered=p.lower() in q.covered) for p in q.key_points],
        model_answer=text,
    )
