"""Deterministic delivery metrics (no LLM): fillers, length, rambling, talk ratio, pace, pauses.

Pace (words per minute) and long pauses need real speech timing, which exists only in
voice mode (milestone 3 fills `speech_s` / `long_pauses`). In text mode they are reported
as None rather than invented from typing time.
"""

import re
from collections import Counter
from dataclasses import dataclass

from pydantic import BaseModel

RAMBLING_WORDS = 250  # ~2 minutes of speech at a typical pace

# Multi-word fillers first so "you know" isn't also counted elsewhere.
_PHRASE_FILLERS = ["you know", "i mean", "kind of", "sort of"]
_WORD_FILLERS = ["um", "umm", "uh", "uhh", "er", "erm", "ah", "basically", "actually", "literally"]
_CANONICAL = {"umm": "um", "uhh": "uh", "erm": "er"}
# "like" is a filler only in some positions. This heuristic skips common verb/comparison
# uses ("I would like", "looks like", "something like that").
_LIKE_RE = re.compile(
    r"(?<!\bwould )(?<!'d )(?<!\bi )(?<!\bwe )(?<!\byou )(?<!\bthey )(?<!\blook )(?<!\blooks )"
    r"(?<!\blooked )(?<!\bfeel )(?<!\bfeels )(?<!\bfelt )(?<!\bseems )(?<!\bsounds )"
    r"(?<!\bsomething )(?<!\banything )(?<!\bjust )\blike\b"
)
_WORD_RE = re.compile(r"[a-z0-9']+(?:-[a-z0-9']+)*")


@dataclass(frozen=True)
class TurnText:
    idx: int
    speaker: str  # "candidate" | "interviewer"
    text: str
    speech_s: float | None = None  # voice mode: seconds of actual speech
    long_pauses: int | None = None  # voice mode: pauses > 3 s inside the answer


class AnswerMetrics(BaseModel):
    turn_idx: int
    words: int
    fillers: int
    filler_rate: float  # per 100 words
    wpm: float | None
    long_pauses: int | None
    rambling: bool


class DeliveryMetrics(BaseModel):
    answers: list[AnswerMetrics]
    answer_count: int
    avg_answer_words: float
    longest_answer_turn: int | None
    longest_answer_words: int
    filler_rate: float  # per 100 candidate words
    top_fillers: list[tuple[str, int]]
    talk_ratio: float  # candidate share of all words spoken, 0..1
    avg_wpm: float | None
    long_pauses: int | None


def count_fillers(text: str) -> Counter[str]:
    t = " " + " ".join(_WORD_RE.findall(text.lower())) + " "
    found: Counter[str] = Counter()
    for phrase in _PHRASE_FILLERS:
        n = t.count(f" {phrase} ")
        if n:
            found[phrase] = n
            t = t.replace(f" {phrase} ", " ")
    for word in _WORD_FILLERS:
        n = len(re.findall(rf"\b{word}\b", t))
        if n:
            found[_CANONICAL.get(word, word)] += n
    like = len(_LIKE_RE.findall(t))
    if like:
        found["like"] = like
    return found


def word_count(text: str) -> int:
    return len(_WORD_RE.findall(text.lower()))


def compute_delivery(turns: list[TurnText]) -> DeliveryMetrics:
    answers: list[AnswerMetrics] = []
    all_fillers: Counter[str] = Counter()
    cand_words = int_words = 0
    for t in turns:
        words = word_count(t.text)
        if t.speaker != "candidate":
            int_words += words
            continue
        cand_words += words
        fillers = count_fillers(t.text)
        all_fillers += fillers
        n_fill = sum(fillers.values())
        answers.append(
            AnswerMetrics(
                turn_idx=t.idx,
                words=words,
                fillers=n_fill,
                filler_rate=round(100 * n_fill / words, 1) if words else 0.0,
                wpm=round(words / (t.speech_s / 60), 1) if t.speech_s else None,
                long_pauses=t.long_pauses,
                rambling=words > RAMBLING_WORDS,
            )
        )
    longest = max(answers, key=lambda a: a.words, default=None)
    wpms = [a.wpm for a in answers if a.wpm is not None]
    pauses = [a.long_pauses for a in answers if a.long_pauses is not None]
    total_words = cand_words + int_words
    return DeliveryMetrics(
        answers=answers,
        answer_count=len(answers),
        avg_answer_words=round(cand_words / len(answers), 1) if answers else 0.0,
        longest_answer_turn=longest.turn_idx if longest else None,
        longest_answer_words=longest.words if longest else 0,
        filler_rate=round(100 * sum(all_fillers.values()) / cand_words, 1) if cand_words else 0.0,
        top_fillers=all_fillers.most_common(5),
        talk_ratio=round(cand_words / total_words, 2) if total_words else 0.0,
        avg_wpm=round(sum(wpms) / len(wpms), 1) if wpms else None,
        long_pauses=sum(pauses) if pauses else None,
    )
