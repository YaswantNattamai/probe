"""CS fundamentals: curated question bank, subject picker, and concept-aware scoring (D35)."""

import random

import pytest
from httpx import AsyncClient

from app.engine.cs_bank import SUBJECTS, load_bank, pick_topics
from app.eval.rubric import applies, load_rubric
from app.eval.say_it_better import unsupported_claims
from app.eval.scoring import score_topic
from app.providers.fake_llm import FakeLLM
from app.schemas.ai import InterviewPlan, PlanTopic
from tests.conftest import new_session, ready_profile


def test_bank_covers_every_subject_with_valid_topics() -> None:
    bank = load_bank()
    titles = [t.title for s in bank.subjects.values() for t in s.topics]
    assert set(bank.subjects) == set(SUBJECTS)
    assert len(titles) == len(set(titles)), "titles must be unique (used to avoid repeats)"
    for s in bank.subjects.values():
        assert len(s.topics) >= 6
        assert {t.level for t in s.topics} == {1, 2, 3}
        assert all(2 <= len(t.targets) <= 4 and t.question.endswith("?") for t in s.topics)


def test_pick_topics_stays_in_chosen_subjects_and_alternates() -> None:
    topics = pick_topics(["dbms", "os"], "medium", 4, rng=random.Random(1))
    prefixes = [t.title.split(":")[0] for t in topics]
    assert set(prefixes) == {"DBMS", "OS"}
    assert prefixes[0] != prefixes[1] and prefixes[2] != prefixes[3]  # round-robin
    assert all(t.kind == "fundamentals" and not t.resume_ref for t in topics)


def test_pick_topics_prefers_the_level_for_the_difficulty() -> None:
    by_title = {t.title: t.level for s in load_bank().subjects.values() for t in s.topics}
    for difficulty, level in (("easy", 1), ("hard", 3)):
        for seed in range(5):
            topics = pick_topics(["networks"], difficulty, 2, rng=random.Random(seed))
            assert all(by_title[t.title] == level for t in topics)


def test_pick_topics_avoids_recent_questions_until_it_runs_out() -> None:
    all_os = {t.title for t in load_bank().subjects["os"].topics}
    first = {t.title for t in pick_topics(["os"], "medium", 3, rng=random.Random(2))}
    again = pick_topics(["os"], "medium", 3, recently_asked=first, rng=random.Random(2))
    assert not first & {t.title for t in again}
    everything = pick_topics(["os"], "medium", 50, recently_asked=all_os)
    assert len(everything) == len(all_os)  # never more than exist, repeats only when needed


def test_unknown_or_empty_subjects_fall_back_to_all() -> None:
    topics = pick_topics([], "medium", 5, rng=random.Random(3))
    assert len({t.title.split(":")[0] for t in topics}) == 5


async def test_cs_session_uses_the_bank_without_an_llm_call(
    user_client: AsyncClient, fake_llm: FakeLLM
) -> None:
    await ready_profile(user_client)
    fake_llm.calls.clear()
    s = await new_session(
        user_client, interview_type="cs_fundamentals", subjects=["dbms", "dsa"], duration_minutes=10
    )
    assert s["subjects"] == ["dbms", "dsa"]
    titles = [t["title"] for t in s["topics"]]  # type: ignore[attr-defined]
    assert titles and all(t.startswith(("DBMS:", "DSA:")) for t in titles)
    assert not [c for c in fake_llm.calls if c[0] == InterviewPlan.__name__]

    again = await new_session(
        user_client, interview_type="cs_fundamentals", subjects=["dbms", "dsa"], duration_minutes=10
    )
    assert not set(titles) & {t["title"] for t in again["topics"]}  # type: ignore[attr-defined]


async def test_mixed_round_asks_fundamentals_only_from_chosen_subjects(
    user_client: AsyncClient,
) -> None:
    await ready_profile(user_client)
    s = await new_session(
        user_client, interview_type="mixed", subjects=["networks"], duration_minutes=15
    )
    kinds = [t["kind"] for t in s["topics"]]  # type: ignore[attr-defined]
    fundamentals = [t["title"] for t in s["topics"] if t["kind"] == "fundamentals"]  # type: ignore[attr-defined]
    assert "project" in kinds and fundamentals
    assert all(t.startswith("Networks:") for t in fundamentals)


async def test_subjects_are_validated_and_ignored_for_other_types(
    user_client: AsyncClient,
) -> None:
    await ready_profile(user_client)
    bad = await user_client.post(
        "/sessions", json={"interview_type": "cs_fundamentals", "subjects": ["astrology"]}
    )
    assert bad.status_code == 422
    s = await new_session(user_client, subjects=["dbms"])  # project deep-dive
    assert s["subjects"] == []


def test_ownership_and_impact_do_not_apply_to_concept_questions() -> None:
    assert not applies("ownership", "fundamentals") and not applies("impact", "fundamentals")
    assert all(applies(d, "project") for d in ("ownership", "impact", "depth"))


async def test_concept_topic_scores_mark_ownership_and_impact_not_applicable() -> None:
    topic = PlanTopic(
        title="Networks: TCP versus UDP",
        kind="fundamentals",
        opening_question="What is the difference between TCP and UDP?",
        probe_targets=["reliable ordered delivery", "lower overhead of UDP"],
        time_allocation_s=120,
    )
    answer = "TCP is reliable and ordered because it retransmits lost packets, UDP is lighter."
    scores = await score_topic(
        FakeLLM(), load_rubric(), topic, [("Interviewer", "TCP vs UDP?"), ("Candidate", answer)]
    )
    for d in ("ownership", "impact"):
        assert scores[d].applicable is False and scores[d].score is None
    assert scores["depth"].applicable is True


@pytest.mark.parametrize(
    ("rewrite", "flags"),
    [
        ("TCP uses a SYN, SYN-ACK and ACK handshake before sending data.", []),
        ("At my internship TCP handled 10000 connections.", ["10000"]),
    ],
)
def test_concept_rewrites_may_add_terms_but_not_numbers(rewrite: str, flags: list[str]) -> None:
    sources = ["TCP is reliable", "What is the difference between TCP and UDP?"]
    assert unsupported_claims(rewrite, sources, numbers_only=True) == flags
    assert unsupported_claims(rewrite, sources)  # the strict project check would flag terms


def test_speech_vocabulary_includes_concept_terms_of_the_planned_questions() -> None:
    from app.engine.cs_bank import concept_terms

    topics = [t for t in pick_topics(["networks"], "medium", 8) if "handshake" in t.title]
    terms = concept_terms(InterviewPlan(topics=topics))
    assert "TCP three-way handshake" in terms and "SYN-ACK" in terms
