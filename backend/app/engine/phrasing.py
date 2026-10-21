"""Turn a policy Decision into the interviewer's spoken line.

The LLM only chooses the wording. The output is sanitised (no markdown or lists, bounded
length) and checked by the protected-attribute guard. If that fails twice, or the LLM is
unavailable, a deterministic template is used so the interview never stalls on phrasing.
"""

import re

from app.engine.guard import mentions_protected_attribute
from app.engine.prompts import phrasing_messages
from app.providers.base import LLMProvider, ProviderError
from app.schemas.ai import PlanTopic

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
    messages = phrasing_messages(persona, action, focus, topic, question, recent)
    for _ in range(2):
        try:
            text = sanitize("".join([t async for t in llm.stream_text(messages, temperature=0.7)]))
        except ProviderError:
            break
        if text and not mentions_protected_attribute(text):
            return text
    return fallback_line(action, focus, question)
