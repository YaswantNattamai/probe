"""Interview plan generation: the LLM proposes, deterministic code validates.

The model is good at writing natural, resume-specific questions, but it can't be trusted
to respect hard constraints. validate_plan() enforces them:
  - project/experience topics must reference an item that really is in the profile,
  - topic kinds must match the interview type,
  - 2-4 probe targets per topic, no protected-attribute questions,
  - topic count and time allocations fit the session duration.
"""

import random

from app.engine.cs_bank import pick_topics
from app.engine.guard import mentions_protected_attribute
from app.engine.prompts import custom_topic_messages, plan_messages
from app.providers.base import LLMProvider
from app.schemas.ai import CandidateProfile, CustomTopicDraft, InterviewPlan, PlanTopic

INTRO_OUTRO_S = 60
ALLOWED_KINDS = {
    "project_deep_dive": {"project", "experience"},
    "behavioural": {"behavioural"},
    "cs_fundamentals": {"fundamentals"},
    "mixed": {"project", "experience", "fundamentals", "behavioural"},
}


class PlanError(Exception):
    pass


class CustomTopicError(Exception):
    """A topic the candidate typed can't be turned into a CS question."""

    def __init__(self, topic: str) -> None:
        super().__init__(topic)
        self.topic = topic


CUSTOM_PREFIX = "Custom: "


async def custom_topics(llm: LLMProvider, texts: list[str], difficulty: str) -> list[PlanTopic]:
    """Turn typed topics into fundamentals questions. The model writes the question and the
    probe targets; code checks scope, the protected-attribute guard and the 2-4 target rule."""
    out: list[PlanTopic] = []
    for text in dict.fromkeys(t.strip() for t in texts if t.strip()):
        draft = await llm.structured(
            custom_topic_messages(text, difficulty), CustomTopicDraft, temperature=0.4
        )
        targets = list(dict.fromkeys(p.strip() for p in draft.probe_targets if p.strip()))[:4]
        question = draft.opening_question.strip()
        if (
            not draft.in_scope
            or len(targets) < 2
            or not question
            or mentions_protected_attribute(question)
        ):
            raise CustomTopicError(text)
        out.append(
            PlanTopic(
                title=CUSTOM_PREFIX + (draft.title.strip() or text)[:60],
                kind="fundamentals",
                resume_ref="",
                opening_question=question,
                probe_targets=targets,
                time_allocation_s=150,
            )
        )
    return out


def max_topics_for(duration_s: int) -> int:
    """Roughly one topic per 2.5 minutes, between 2 and 6."""
    return max(2, min(6, duration_s // 150))


def validate_plan(
    plan: InterviewPlan, profile: CandidateProfile, interview_type: str, duration_s: int
) -> InterviewPlan:
    resume_items = {p.name.strip().lower(): p.name for p in profile.projects}
    resume_items |= {e.organization.strip().lower(): e.organization for e in profile.experience}
    allowed = ALLOWED_KINDS[interview_type]

    topics: list[PlanTopic] = []
    seen_refs: set[str] = set()
    for t in plan.topics:
        if t.kind not in allowed or mentions_protected_attribute(t.opening_question):
            continue
        if t.kind in ("project", "experience"):
            ref = t.resume_ref.strip().lower()
            if ref not in resume_items or ref in seen_refs:
                continue  # hallucinated or duplicate resume item
            seen_refs.add(ref)
            t = t.model_copy(update={"resume_ref": resume_items[ref]})
        targets = list(dict.fromkeys(p.strip() for p in t.probe_targets if p.strip()))[:4]
        if len(targets) < 2 or not t.opening_question.strip():
            continue
        topics.append(t.model_copy(update={"probe_targets": targets}))

    topics = topics[: max_topics_for(duration_s)]
    if topics:
        # Rescale allocations proportionally so they fill the available time exactly.
        available = max(30 * len(topics), duration_s - INTRO_OUTRO_S)
        total = sum(t.time_allocation_s for t in topics)
        topics = [
            t.model_copy(
                update={
                    "time_allocation_s": max(30, round(t.time_allocation_s * available / total))
                }
            )
            for t in topics
        ]
    return InterviewPlan(topics=topics)


async def generate_plan(
    llm: LLMProvider,
    profile: CandidateProfile,
    interview_type: str,
    difficulty: str,
    duration_s: int,
) -> InterviewPlan:
    messages = plan_messages(
        profile, interview_type, difficulty, duration_s, max_topics_for(duration_s)
    )
    for _ in range(2):
        plan = validate_plan(
            await llm.structured(messages, InterviewPlan, temperature=0.5),
            profile,
            interview_type,
            duration_s,
        )
        if plan.topics:
            return plan
    raise PlanError("could not generate a valid interview plan")


async def build_plan(
    llm: LLMProvider,
    profile: CandidateProfile,
    interview_type: str,
    difficulty: str,
    duration_s: int,
    *,
    subjects: list[str] | None = None,
    recently_asked: set[str] | None = None,
    selected: list[PlanTopic] | None = None,
    rng: random.Random | None = None,
) -> InterviewPlan:
    """CS fundamentals come from the curated bank (no LLM call). A mixed round keeps the LLM's
    resume-based topics and swaps its fundamentals topics for bank questions on the chosen
    subjects, so the subject picker is always respected (D35)."""
    subjects = subjects or []
    recent = recently_asked or set()
    if interview_type == "cs_fundamentals":
        # Topics the candidate chose (bank picks and typed topics) replace random selection.
        topics = (
            list(selected)
            if selected
            else pick_topics(
                subjects, difficulty, max_topics_for(duration_s), recently_asked=recent, rng=rng
            )
        )
        plan = validate_plan(InterviewPlan(topics=topics), profile, interview_type, duration_s)
        if not plan.topics:
            raise PlanError("question bank produced no topics")
        return plan

    plan = await generate_plan(llm, profile, interview_type, difficulty, duration_s)
    if interview_type != "mixed":
        return plan
    slots = [i for i, t in enumerate(plan.topics) if t.kind == "fundamentals"]
    bank = (
        list(selected)
        if selected
        else pick_topics(subjects, difficulty, len(slots), recently_asked=recent, rng=rng)
    )
    topics = list(plan.topics)
    for i, b in zip(slots, bank, strict=False):
        topics[i] = b.model_copy(update={"time_allocation_s": topics[i].time_allocation_s})
    if selected and len(bank) > len(slots):
        # The candidate chose more fundamentals topics than the model planned: insert the rest
        # after the last fundamentals slot (before the closing behavioural topic), then re-fit
        # the time budget. The API caps the count so the plan still fits the duration.
        at = (slots[-1] + 1) if slots else max(1, len(topics) - 1)
        topics[at:at] = bank[len(slots) :]
        return validate_plan(InterviewPlan(topics=topics), profile, interview_type, duration_s)
    return InterviewPlan(topics=topics)
