"""Next-action policy: plain deterministic code, no LLM (spec 7.3).

The LLM *judges* the answer (AnswerAssessment) and *phrases* the question, but this
function alone decides *what kind* of question comes next. Benefits:
  - predictable, unit-testable behaviour and a hard cap on follow-ups,
  - time management that never drifts,
  - prompt injection can't change control flow.
"""

from dataclasses import dataclass
from enum import StrEnum

from app.schemas.ai import AnswerAssessment, PlanTopic


class Action(StrEnum):
    FOLLOW_UP = "FOLLOW_UP"
    CLARIFY = "CLARIFY"
    NEXT_TOPIC = "NEXT_TOPIC"
    WRAP_UP = "WRAP_UP"


@dataclass(frozen=True)
class PolicyConfig:
    max_follow_ups: dict[str, int]
    max_clarifications: int = 1
    wrap_up_at_remaining_s: int = 45
    topic_overrun_factor: float = 1.3


DEFAULT_CONFIG = PolicyConfig(max_follow_ups={"easy": 2, "medium": 2, "hard": 3})


@dataclass(frozen=True)
class PolicyInput:
    assessment: AnswerAssessment
    topic: PlanTopic
    is_last_topic: bool
    difficulty: str
    remaining_s: float
    topic_elapsed_s: float
    follow_ups_on_topic: int
    clarifications_on_topic: int
    already_probed: frozenset[str]
    challenge_claims_first: bool


@dataclass(frozen=True)
class Decision:
    action: Action
    focus: str  # the probe target or claim a follow-up is about ("" otherwise)
    reason: str  # for logs, the report, and interview explanations
    focus_is_claim: bool = False


def decide(p: PolicyInput, cfg: PolicyConfig = DEFAULT_CONFIG) -> Decision:
    def move_on(reason: str) -> Decision:
        if p.is_last_topic:
            return Decision(Action.WRAP_UP, "", f"{reason}; no topics left")
        return Decision(Action.NEXT_TOPIC, "", reason)

    if p.remaining_s <= cfg.wrap_up_at_remaining_s:
        return Decision(Action.WRAP_UP, "", "time is nearly up")

    a = p.assessment
    if a.classification in ("non_answer", "off_topic"):
        if p.clarifications_on_topic < cfg.max_clarifications:
            return Decision(Action.CLARIFY, "", f"answer was {a.classification}")
        return move_on(f"still {a.classification} after clarifying")

    if p.topic_elapsed_s > p.topic.time_allocation_s * cfg.topic_overrun_factor:
        return move_on("topic is over its time allocation")
    if p.follow_ups_on_topic >= cfg.max_follow_ups.get(p.difficulty, 2):
        return move_on("follow-up limit reached for this topic")

    claims = [c for c in a.claims_to_verify if c not in p.already_probed]
    missing = [t for t in a.missing_probe_targets if t not in p.already_probed]
    candidates = (claims + missing) if p.challenge_claims_first else (missing + claims)
    if a.classification != "complete" or candidates:
        if candidates:
            kind = "claim" if candidates[0] in claims else "missing target"
            return Decision(
                Action.FOLLOW_UP, candidates[0], f"probe {kind}", focus_is_claim=kind == "claim"
            )
        if a.classification in ("vague", "partially_correct", "incorrect"):
            return Decision(
                Action.FOLLOW_UP, "specific details and examples", f"answer was {a.classification}"
            )
    return move_on("topic covered")
