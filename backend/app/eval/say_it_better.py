""" "Say it better": rewrites of the weakest answers that never invent facts.

Pipeline: pick the weakest answers -> LLM rewrite (unknowns become [placeholders]) ->
`unsupported_claims()` flags any number or named entity that is in neither the original
answer nor the profile -> one retry with the flags fed back -> if still flagged, the
rewrite is withheld (only "what was missing" is shown). Flags are stored so the
hallucination rate can be tracked (docs/EVAL.md).
"""

import re
from dataclasses import dataclass

from app.engine.prompts import say_it_better_messages
from app.providers.base import LLMProvider
from app.schemas.ai import AnswerAssessment, CandidateProfile
from app.schemas.report import SayItBetterDraft, SayItBetterItem

MAX_ITEMS = 3
_SEVERITY = {"incorrect": 0, "vague": 1, "partially_correct": 2}

_PLACEHOLDER_RE = re.compile(r"\[[^\]]*\]")
_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)*")
# Named things: capitalised words not at a sentence start, or tokens with inner capitals or
# digits (PostgreSQL, gRPC, S3, AWS).
_ENTITY_RE = re.compile(r"\b(?:[A-Z][\w+#.-]*|[a-z]+[A-Z][\w+#.-]*|[A-Za-z]+\d[\w-]*)\b")
_STOP = {"I", "I'm", "I've", "I'd", "I'll", "OK", "Okay"}


@dataclass(frozen=True)
class AnswerForRewrite:
    turn_idx: int
    question: str
    answer: str
    assessment: AnswerAssessment
    topic_kind: str = "project"
    probe_targets: tuple[str, ...] = ()

    @property
    def is_concept(self) -> bool:
        return self.topic_kind == "fundamentals"


def pick_weakest(answers: list[AnswerForRewrite], limit: int = MAX_ITEMS) -> list[AnswerForRewrite]:
    """Weakest = worst classification, then most missing targets. Non-answers and off-topic
    answers are skipped: there is nothing of the candidate's to improve on."""
    eligible = [a for a in answers if a.assessment.classification in _SEVERITY]
    eligible.sort(
        key=lambda a: (
            _SEVERITY[a.assessment.classification],
            -len(a.assessment.missing_probe_targets),
        )
    )
    return eligible[:limit]


def _sentence_starts(text: str) -> set[int]:
    return {0} | {m.end() for m in re.finditer(r"[.!?]\s+", text)}


def unsupported_claims(
    rewrite: str, sources: list[str], *, numbers_only: bool = False
) -> list[str]:
    """Numbers and named entities in `rewrite` that appear in none of `sources`.

    numbers_only: for concept answers (fundamentals) a better answer SHOULD add correct
    terminology the candidate didn't use, so only invented numbers are flagged (D35)."""
    text = _PLACEHOLDER_RE.sub(" ", rewrite)
    source = " ".join(sources)
    source_lower = source.lower()
    source_numbers = {n.replace(",", "") for n in _NUMBER_RE.findall(source)}
    flags: list[str] = []
    for m in _NUMBER_RE.finditer(text):
        if m.group().replace(",", "") not in source_numbers:
            flags.append(m.group())
    if numbers_only:
        return list(dict.fromkeys(flags))
    starts = _sentence_starts(text)
    for m in _ENTITY_RE.finditer(text):
        word = m.group().rstrip(".")
        if word in _STOP or word.isdigit():
            continue
        if m.start() in starts and word[1:].islower():
            continue  # an ordinary capitalised first word of a sentence
        if not re.search(rf"(?<![\w]){re.escape(word.lower())}(?![\w])", source_lower):
            flags.append(word)
    return list(dict.fromkeys(flags))


async def say_it_better(
    llm: LLMProvider, answers: list[AnswerForRewrite], profile: CandidateProfile
) -> list[SayItBetterItem]:
    items: list[SayItBetterItem] = []
    sources_profile = profile.model_dump_json()
    for a in pick_weakest(answers):
        missing = a.assessment.missing_probe_targets
        sources = [a.answer, sources_profile, a.question, *a.probe_targets]
        flags: list[str] = []
        draft: SayItBetterDraft | None = None
        for _ in range(2):
            draft = await llm.structured(
                say_it_better_messages(
                    a.question, a.answer, missing, profile, flags or None, concept=a.is_concept
                ),
                SayItBetterDraft,
                temperature=0.4,
            )
            flags = unsupported_claims(draft.improved_answer, sources, numbers_only=a.is_concept)
            if not flags:
                break
        assert draft is not None
        items.append(
            SayItBetterItem(
                turn_idx=a.turn_idx,
                question=a.question,
                original=a.answer,
                missing=draft.missing or missing,
                improved_answer=None if flags else draft.improved_answer,
                unsupported_claims=flags,
            )
        )
    return items
