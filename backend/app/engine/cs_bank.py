"""CS fundamentals question bank: deterministic topic selection by subject and difficulty.

Fundamentals questions don't depend on the resume, so they come from a curated bank instead of
the LLM: the interview starts instantly, costs no tokens, and the probe targets the judge
checks against are known to be correct. The LLM still phrases follow-ups live (D35).
"""

import random
import re
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, field_validator

from app.schemas.ai import InterviewPlan, PlanTopic

Subject = Literal["dbms", "os", "networks", "dsa", "oop"]
SUBJECTS: tuple[Subject, ...] = ("dbms", "os", "networks", "dsa", "oop")

# Which bank levels each difficulty prefers, best first. Every level stays reachable so a
# narrow subject choice never runs out of questions.
LEVEL_PREFERENCE = {"easy": (1, 2, 3), "medium": (2, 1, 3), "hard": (3, 2, 1)}
DEFAULT_TOPIC_S = 150


class BankTopic(BaseModel):
    title: str
    level: int = Field(ge=1, le=3)
    question: str
    targets: list[str]

    @field_validator("targets")
    @classmethod
    def _two_to_four(cls, v: list[str]) -> list[str]:
        if not 2 <= len(v) <= 4:
            raise ValueError("each topic needs 2-4 probe targets")
        return v


class BankSubject(BaseModel):
    label: str
    topics: list[BankTopic]


class Bank(BaseModel):
    version: int
    subjects: dict[str, BankSubject]

    @field_validator("subjects")
    @classmethod
    def _known_subjects(cls, v: dict[str, BankSubject]) -> dict[str, BankSubject]:
        if set(v) != set(SUBJECTS):
            raise ValueError(f"bank must define exactly {SUBJECTS}")
        return v


@lru_cache
def load_bank() -> Bank:
    data = yaml.safe_load((Path(__file__).with_name("cs_bank.yaml")).read_text(encoding="utf-8"))
    return Bank.model_validate(data)


def subject_labels() -> dict[str, str]:
    return {k: s.label for k, s in load_bank().subjects.items()}


def pick_topics(
    subjects: list[str],
    difficulty: str,
    count: int,
    *,
    recently_asked: set[str] | frozenset[str] = frozenset(),
    rng: random.Random | None = None,
) -> list[PlanTopic]:
    """Round-robin across the chosen subjects. Within a subject: questions not asked in the
    candidate's recent interviews first, then the level that fits the difficulty, then random."""
    rng = rng or random.Random()
    bank = load_bank()
    prefs = LEVEL_PREFERENCE.get(difficulty, LEVEL_PREFERENCE["medium"])
    chosen = [s for s in dict.fromkeys(subjects) if s in bank.subjects] or list(SUBJECTS)
    rng.shuffle(chosen)  # which subject comes first varies between interviews

    queues: dict[str, list[BankTopic]] = {}
    for s in chosen:
        topics = list(bank.subjects[s].topics)
        rng.shuffle(topics)  # random tie-break among equally good candidates
        topics.sort(key=lambda t: (t.title in recently_asked, prefs.index(t.level)))
        queues[s] = topics

    picked: list[BankTopic] = []
    while len(picked) < count and any(queues.values()):
        for s in chosen:
            if queues[s] and len(picked) < count:
                picked.append(queues[s].pop(0))
    return [_to_plan_topic(t) for t in picked]


# Acronyms and hyphenated technical terms (TCP, SYN-ACK, B-tree, 3NF) that speech recognition
# tends to mishear. Plain lowercase jargon comes from the topic titles instead.
_TECH_TOKEN = re.compile(r"\b(?:[A-Z]{2,}[\w-]*|[A-Za-z]+-[A-Za-z0-9+]+|\d[A-Z]{2,})\b")


def concept_terms(plan: InterviewPlan) -> list[str]:
    """Words a speech recogniser should expect for the plan's fundamentals questions, e.g.
    'mutex and semaphore', 'SYN-ACK', 'B-tree', '3NF' (D35)."""
    terms: list[str] = []
    for t in plan.topics:
        if t.kind != "fundamentals":
            continue
        terms.append(t.title.split(":", 1)[-1].strip())
        for text in (t.opening_question, *t.probe_targets):
            terms += _TECH_TOKEN.findall(text)
    return list(dict.fromkeys(terms))


def _to_plan_topic(t: BankTopic) -> PlanTopic:
    return PlanTopic(
        title=t.title,
        kind="fundamentals",
        resume_ref="",
        opening_question=t.question,
        probe_targets=list(t.targets),
        time_allocation_s=DEFAULT_TOPIC_S,
    )


def topics_by_title(titles: list[str]) -> list[PlanTopic]:
    """Bank topics the candidate picked, in the order given. Raises KeyError for unknown titles."""
    index = {t.title: t for s in load_bank().subjects.values() for t in s.topics}
    return [_to_plan_topic(index[title]) for title in dict.fromkeys(titles)]


def catalogue() -> list[dict[str, object]]:
    """Every subject with its topic titles and levels, for the topic picker."""
    return [
        {
            "key": key,
            "label": s.label,
            "topics": [{"title": t.title, "level": t.level} for t in s.topics],
        }
        for key, s in load_bank().subjects.items()
    ]
