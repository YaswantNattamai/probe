"""Output guard: the interviewer must never ask about protected attributes (spec 7.5).

The system prompt already forbids it; this is the deterministic second layer that does not
rely on the model's obedience. Patterns target questions about *the candidate* rather than
bare words, to avoid false positives on technical vocabulary ("race condition",
"child process", "parent node").
"""

import re

_PATTERNS = [
    r"\bhow old\b",
    r"\byour age\b",
    r"\bage are you\b",
    r"\b(date|year|place) of birth\b",
    r"\b(when|where) were you born\b",
    r"\breligio\w*",
    r"\bcaste\b",
    r"\b(are|were) you married\b",
    r"\bmarital\b",
    r"\bspouse\b",
    r"\byour (husband|wife|boyfriend|girlfriend)\b",
    r"\bpregnan\w*",
    r"\b(do you have|planning to have|plan to have|want to have)\b"
    r".{0,20}\b(children|kids|a baby)\b",
    r"\bfamily plans?\b",
    r"\bdisabilit\w*|\bdisabled\b",
    r"\b(medical|health) (condition|issues?|problems?)\b",
    r"\bsexual\w*",
    r"\bpolitic\w* (views?|party|affiliation|leaning)\b",
    r"\bwho did you vote\b",
    r"\bnationality\b|\bcitizenship\b",
    r"\bethnic\w*",
    r"\bwhere are you (originally )?from\b",
    r"\byour gender\b",
]
_PROTECTED_RE = re.compile("|".join(_PATTERNS), re.IGNORECASE)


def mentions_protected_attribute(text: str) -> bool:
    return _PROTECTED_RE.search(text) is not None
