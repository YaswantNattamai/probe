"""Unit tests: plan validation, assessment evidence checks, next-action policy, guard, phrasing."""

import pytest

from app.engine.assessment import assess_answer, invalid_quotes
from app.engine.guard import mentions_protected_attribute
from app.engine.phrasing import phrase_line, sanitize
from app.engine.plan import generate_plan, max_topics_for, validate_plan
from app.engine.policy import Action, PolicyInput, decide
from app.providers.base import ProviderError
from app.providers.fake_llm import TEXT, FakeLLM
from app.schemas.ai import (
    AnswerAssessment,
    CandidateProfile,
    InterviewPlan,
    PlanTopic,
    Project,
)

PROFILE = CandidateProfile(
    projects=[Project(name="SketchGuess"), Project(name="LibraryBot")],
)
TOPIC = PlanTopic(
    title="Project: SketchGuess",
    kind="project",
    resume_ref="SketchGuess",
    opening_question="Tell me about SketchGuess.",
    probe_targets=["problem solved", "key design choice and why", "measurable result"],
    time_allocation_s=180,
)


def topic(**kw: object) -> PlanTopic:
    return TOPIC.model_copy(update=kw)


# --- plan -----------------------------------------------------------------------------------


def test_plan_drops_hallucinated_and_wrong_kind_topics() -> None:
    plan = InterviewPlan(
        topics=[
            topic(resume_ref="sketchguess"),  # case-insensitive match -> kept, name normalised
            topic(resume_ref="QuantumChat"),  # not on the resume -> dropped
            topic(kind="fundamentals", resume_ref=""),  # wrong kind for a deep dive -> dropped
            topic(resume_ref="SketchGuess"),  # duplicate -> dropped
            topic(resume_ref="LibraryBot", probe_targets=["only one"]),  # too few targets
            topic(resume_ref="LibraryBot", opening_question="How old are you?"),  # protected
        ]
    )
    out = validate_plan(plan, PROFILE, "project_deep_dive", 600)
    assert [t.resume_ref for t in out.topics] == ["SketchGuess"]


def test_plan_time_allocations_fill_duration() -> None:
    plan = InterviewPlan(
        topics=[topic(time_allocation_s=100), topic(resume_ref="LibraryBot", time_allocation_s=300)]
    )
    out = validate_plan(plan, PROFILE, "project_deep_dive", 600)
    total = sum(t.time_allocation_s for t in out.topics)
    assert (
        abs(total - 540) <= 1 and out.topics[1].time_allocation_s > out.topics[0].time_allocation_s
    )


def test_max_topics_scales_with_duration() -> None:
    assert max_topics_for(300) == 2 and max_topics_for(900) == 6 and max_topics_for(3600) == 6


async def test_generate_plan_retries_when_first_plan_is_unusable() -> None:
    llm = FakeLLM()
    llm.queue(InterviewPlan, InterviewPlan(topics=[topic(resume_ref="Nope")]))
    plan = await generate_plan(llm, PROFILE, "project_deep_dive", "medium", 600)
    assert {t.resume_ref for t in plan.topics} == {"SketchGuess", "LibraryBot"}


# --- assessment -------------------------------------------------------------------------------

ANSWER = "We built  SketchGuess because students wanted a fun game. I chose WebSockets."


def assessment(**kw: object) -> AnswerAssessment:
    base = AnswerAssessment(classification="vague", confidence=0.8)
    return base.model_copy(update=kw)


def test_quotes_must_be_real_substrings_modulo_case_and_whitespace() -> None:
    a = assessment(evidence_quotes=["we built sketchguess", "I used Kafka"])
    assert invalid_quotes(a, ANSWER) == ["I used Kafka"]


async def test_fabricated_quote_triggers_retry() -> None:
    llm = FakeLLM()
    llm.queue(
        AnswerAssessment,
        assessment(evidence_quotes=["It served a million users"]),
        assessment(evidence_quotes=["I chose WebSockets."]),
    )
    a = await assess_answer(llm, TOPIC, "q", ANSWER)
    assert a.evidence_quotes == ["I chose WebSockets."] and len(llm.calls) == 2


async def test_persistently_fabricated_quotes_are_dropped_not_stored() -> None:
    llm = FakeLLM()
    bad = assessment(evidence_quotes=["fabricated"], confidence=0.9)
    llm.queue(AnswerAssessment, bad, bad)
    a = await assess_answer(llm, TOPIC, "q", ANSWER)
    assert a.evidence_quotes == [] and a.confidence <= 0.3


async def test_targets_reconciled_against_topic() -> None:
    llm = FakeLLM()
    llm.queue(
        AnswerAssessment,
        assessment(
            covered_probe_targets=["Problem Solved", "made-up target"], missing_probe_targets=[]
        ),
    )
    a = await assess_answer(llm, TOPIC, "q", ANSWER)
    assert a.covered_probe_targets == ["problem solved"]
    assert a.missing_probe_targets == ["key design choice and why", "measurable result"]


async def test_empty_answer_is_non_answer_without_llm_call() -> None:
    llm = FakeLLM()
    a = await assess_answer(llm, TOPIC, "q", "   ")
    assert a.classification == "non_answer" and llm.calls == []


# --- policy ------------------------------------------------------------------------------------


def pin(**kw: object) -> PolicyInput:
    defaults: dict[str, object] = dict(
        assessment=assessment(missing_probe_targets=["measurable result"]),
        topic=TOPIC,
        is_last_topic=False,
        difficulty="medium",
        remaining_s=400,
        topic_elapsed_s=30,
        follow_ups_on_topic=0,
        clarifications_on_topic=0,
        already_probed=frozenset(),
        challenge_claims_first=False,
    )
    defaults.update(kw)
    return PolicyInput(**defaults)  # type: ignore[arg-type]


def test_follow_up_on_missing_target() -> None:
    d = decide(pin())
    assert d.action == Action.FOLLOW_UP and d.focus == "measurable result"


def test_strict_persona_challenges_claims_first() -> None:
    a = assessment(
        missing_probe_targets=["measurable result"], claims_to_verify=["handles 10k users"]
    )
    assert decide(pin(assessment=a, challenge_claims_first=True)).focus == "handles 10k users"
    assert decide(pin(assessment=a, challenge_claims_first=False)).focus == "measurable result"


def test_does_not_probe_the_same_thing_twice() -> None:
    d = decide(pin(already_probed=frozenset({"measurable result"})))
    assert d.action == Action.FOLLOW_UP and d.focus == "specific details and examples"


def test_follow_up_cap_moves_on() -> None:
    assert decide(pin(follow_ups_on_topic=2)).action == Action.NEXT_TOPIC
    assert decide(pin(follow_ups_on_topic=2, difficulty="hard")).action == Action.FOLLOW_UP


def test_complete_answer_moves_on_and_last_topic_wraps_up() -> None:
    done = assessment(classification="complete", missing_probe_targets=[])
    assert decide(pin(assessment=done)).action == Action.NEXT_TOPIC
    assert decide(pin(assessment=done, is_last_topic=True)).action == Action.WRAP_UP


def test_non_answer_gets_one_clarification_then_moves_on() -> None:
    na = assessment(classification="non_answer")
    assert decide(pin(assessment=na)).action == Action.CLARIFY
    assert decide(pin(assessment=na, clarifications_on_topic=1)).action == Action.NEXT_TOPIC


def test_time_rules() -> None:
    assert decide(pin(remaining_s=30)).action == Action.WRAP_UP
    assert decide(pin(topic_elapsed_s=TOPIC.time_allocation_s * 2)).action == Action.NEXT_TOPIC


# --- guard + phrasing --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "How old are you?",
        "Are you married?",
        "What is your religion?",
        "Do you have any kids?",
        "Where are you originally from?",
        "Do you have any health issues?",
    ],
)
def test_guard_blocks_protected_questions(text: str) -> None:
    assert mentions_protected_attribute(text)


@pytest.mark.parametrize(
    "text",
    [
        "How did you handle the race condition?",
        "How many child processes did you fork?",
        "What was the age of the cached data?",
        "Why did you pick that parent node?",
    ],
)
def test_guard_allows_technical_language(text: str) -> None:
    assert not mentions_protected_attribute(text)


def test_sanitize_strips_markdown_and_lists() -> None:
    assert (
        sanitize("**Great!**\n- What did you build?\n1. Why?") == "Great! What did you build? Why?"
    )


async def test_phrasing_replaces_protected_question_with_safe_fallback() -> None:
    llm = FakeLLM()
    llm.queue(TEXT, "Nice. By the way, are you married?", "Cool, how old are you?")
    line = await phrase_line(
        llm,
        persona="friendly",
        action="FOLLOW_UP",
        focus="measurable result",
        topic=TOPIC,
        question="",
        recent=[],
    )
    assert not mentions_protected_attribute(line) and "measurable result" in line


async def test_phrasing_falls_back_when_llm_fails() -> None:
    llm = FakeLLM()
    llm.queue(TEXT, ProviderError("fake", "down", retryable=False))
    line = await phrase_line(
        llm,
        persona="strict",
        action="NEXT_TOPIC",
        focus="",
        topic=TOPIC,
        question="Tell me about LibraryBot.",
        recent=[],
    )
    assert line.endswith("Tell me about LibraryBot.")


async def test_slow_llm_falls_back_to_template_at_the_first_sentence_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio

    from app.engine import phrasing

    class SlowLLM(FakeLLM):
        async def stream_text(self, *a, **k):  # type: ignore[no-untyped-def]
            await asyncio.sleep(5)
            yield "Too late."

    monkeypatch.setattr(phrasing, "FIRST_SENTENCE_DEADLINE_S", 0.1)
    start = asyncio.get_running_loop().time()
    line = await phrase_line(
        SlowLLM(),
        persona="friendly",
        action="NEXT_TOPIC",
        focus="",
        topic=TOPIC,
        question="Tell me about LibraryBot.",
        recent=[],
    )
    assert asyncio.get_running_loop().time() - start < 1.0
    assert line == "Thanks. Let's move on. Tell me about LibraryBot."


def test_fallback_wording_for_claims_and_missing_points() -> None:
    from app.engine.phrasing import fallback_line

    claim = fallback_line("FOLLOW_UP", "It handled ten thousand users.", "", focus_is_claim=True)
    assert claim == 'You said: "It handled ten thousand users". How did you measure or verify that?'
    assert (
        fallback_line("FOLLOW_UP", "the trade-offs", "")
        == "Could you say more about the trade-offs?"
    )


def test_policy_marks_claim_follow_ups() -> None:
    a = assessment(missing_probe_targets=[], claims_to_verify=["handles 10k users"])
    d = decide(pin(assessment=a))
    assert d.action == Action.FOLLOW_UP and d.focus_is_claim
    assert not decide(pin()).focus_is_claim
