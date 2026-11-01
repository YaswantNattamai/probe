"""Turn a policy Decision into the interviewer's spoken line, streamed sentence by sentence.

The LLM only chooses the wording. Each sentence is sanitised (no markdown or lists) and
checked by the protected-attribute guard *before* it is released, because once a sentence
reaches TTS it has been said. Recovery rules:
  - guard trips before anything was released: regenerate once, then use the template;
  - guard trips or the LLM fails after some sentences were released: stop and finish with
    the deterministic template, so the candidate still hears a proper question;
  - LLM unavailable from the start: template.
The interview therefore never stalls or goes silent because of phrasing.
"""

import re
from collections.abc import AsyncIterator

from app.engine.guard import mentions_protected_attribute
from app.engine.prompts import phrasing_messages
from app.providers.base import LLMProvider, ProviderError
from app.schemas.ai import PlanTopic
from app.voice.sentence_chunker import SentenceChunker

MAX_WORDS = 60


def sanitize(text: str) -> str:
    text = re.sub(r"[*_#`>]+", "", text)  # markdown emphasis, headings, code, quotes
    text = re.sub(r"^\s*(?:[-•]|\d+[.)])\s+", "", text, flags=re.MULTILINE)  # list markers
    text = re.sub(r"\s+", " ", text).strip()
    words = text.split()
    if len(words) > MAX_WORDS:
        text = " ".join(words[:MAX_WORDS]).rstrip(",;:") + "?"
    return text


def fallback_line(action: str, focus: str, question: str) -> str:
    return {
        "OPEN": f"Hi, thanks for joining. Let's begin. {question}",
        "FOLLOW_UP": f"Could you go a little deeper on that, specifically the {focus}?",
        "CLARIFY": f"Let me rephrase. {question}",
        "NEXT_TOPIC": f"Thanks. Let's move on. {question}",
        "WRAP_UP": "Thank you, that's the end of the interview. "
        "Your feedback will be ready shortly.",
    }[action]


class _GuardTripped(Exception):
    pass


async def phrase_sentences(
    llm: LLMProvider,
    *,
    persona: str,
    action: str,
    focus: str,
    topic: PlanTopic,
    question: str,
    recent: list[tuple[str, str]],
) -> AsyncIterator[str]:
    messages = phrasing_messages(persona, action, focus, topic, question, recent)
    released = 0
    for _ in range(2):
        words = 0
        chunker = SentenceChunker()
        try:
            async for token in llm.stream_text(messages, temperature=0.7):
                for sentence in chunker.feed(token):
                    clean = sanitize(sentence)
                    if not clean:
                        continue
                    if mentions_protected_attribute(clean):
                        raise _GuardTripped
                    released += 1
                    words += len(clean.split())
                    yield clean
                    if words >= MAX_WORDS:
                        return
            for sentence in chunker.flush():
                clean = sanitize(sentence)
                if clean and mentions_protected_attribute(clean):
                    raise _GuardTripped
                if clean:
                    released += 1
                    yield clean
            if released:
                return
        except (_GuardTripped, ProviderError) as exc:
            if released or isinstance(exc, ProviderError):
                break
    yield fallback_line(action, focus, question)


async def phrase_line(
    llm: LLMProvider,
    *,
    persona: str,
    action: str,
    focus: str,
    topic: PlanTopic,
    question: str,
    recent: list[tuple[str, str]],
) -> str:
    """Whole-line convenience wrapper around phrase_sentences()."""
    parts = [
        s
        async for s in phrase_sentences(
            llm,
            persona=persona,
            action=action,
            focus=focus,
            topic=topic,
            question=question,
            recent=recent,
        )
    ]
    return " ".join(parts)
