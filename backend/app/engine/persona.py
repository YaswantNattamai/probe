"""Interviewer personas. They change tone and follow-up appetite, never the scoring."""

from dataclasses import dataclass


@dataclass(frozen=True)
class PersonaSpec:
    label: str
    style: str
    # The strict persona challenges claims before probing missing targets.
    challenge_claims_first: bool


PERSONAS: dict[str, PersonaSpec] = {
    "friendly": PersonaSpec(
        label="Friendly campus interviewer",
        style="You are a friendly, encouraging campus interviewer at a tech company. "
        "You are warm but still expect concrete answers.",
        challenge_claims_first=False,
    ),
    "strict": PersonaSpec(
        label="Strict senior engineer",
        style="You are a strict, direct senior software engineer. You are polite but terse, "
        "and you push on vague claims and ask for numbers and specifics.",
        challenge_claims_first=True,
    ),
    "hr": PersonaSpec(
        label="HR interviewer",
        style="You are a professional HR interviewer focused on behaviour, teamwork, "
        "ownership and communication.",
        challenge_claims_first=False,
    ),
}
