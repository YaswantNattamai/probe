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

import asyncio
import re
from collections.abc import AsyncIterator

from app.engine.guard import mentions_protected_attribute
from app.engine.prompts import phrasing_messages
from app.providers.base import LLMProvider, ProviderError
from app.schemas.ai import PlanTopic
from app.voice.sentence_chunker import SentenceChunker

MAX_WORDS = 60
# Live budget for the first sentence. Past this, silence hurts more than a plainer question:
# the deterministic template is spoken instead (measured need: free-tier Gemini at peak took
# 9-14 s to its first token).
FIRST_SENTENCE_DEADLINE_S = 4.0


def sanitize(text: str) -> str:
    text = re.sub(r"[*_#`>]+", "", text)  # markdown emphasis, headings, code, quotes
    text = re.sub(r"^\s*(?:[-•]|\d+[.)])\s+", "", text, flags=re.MULTILINE)  # list markers
    text = re.sub(r"\s+", " ", text).strip()
    words = text.split()
    if len(words) > MAX_WORDS:
        text = " ".join(words[:MAX_WORDS]).rstrip(",;:") + "?"
    return text


def fallback_line(action: str, focus: str, question: str, focus_is_claim: bool = False) -> str:
    if action == "FOLLOW_UP" and focus_is_claim:
        claim = focus.strip().rstrip(".!?")
        return f'You said: "{claim}". How did you measure or verify that?'
    return {
        "OPEN": f"Hi, thanks for joining. Let's begin. {question}",
        "FOLLOW_UP": f"Could you say more about {focus}?",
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
    focus_is_claim: bool = False,
) -> AsyncIterator[str]:
    messages = phrasing_messages(persona, action, focus, topic, question, recent)
    released = 0
    loop = asyncio.get_running_loop()
    deadline = loop.time() + FIRST_SENTENCE_DEADLINE_S
    for _ in range(2):
        words = 0
        chunker = SentenceChunker()
        stream = llm.stream_text(messages, temperature=0.7)
        try:
            while True:
                try:
                    if released:
                        token = await anext(stream)
                    else:
                        remaining = deadline - loop.time()
                        if remaining <= 0:
                            raise TimeoutError
                        token = await asyncio.wait_for(anext(stream), remaining)
                except StopAsyncIteration:
                    break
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
        except TimeoutError:
            break  # too slow: speak the template now rather than leave the candidate waiting
        except (_GuardTripped, ProviderError) as exc:
            if released or isinstance(exc, ProviderError):
                break
        finally:
            aclose = getattr(stream, "aclose", None)
            if aclose is not None:
                await aclose()
    yield fallback_line(action, focus, question, focus_is_claim)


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
