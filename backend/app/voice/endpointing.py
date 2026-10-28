"""End-of-turn detection: VAD speech/silence frames + the live partial transcript.

Rule: the turn ends after `base_silence_ms` of silence (default 700 ms). If the partial
transcript ends mid-thought (a filler, a conjunction, a preposition, an article, or a
trailing comma) the candidate is probably thinking, so the required silence is extended
to `extended_silence_ms` (default 1500 ms). People pause mid-sentence far more than they
pause after finishing one.

The same frame stream drives barge-in detection: speech is "sustained" once it has lasted
`min_speech_ms` (default 250 ms), which ignores coughs, clicks and short noises.
"""

import re
from dataclasses import dataclass
from enum import StrEnum

# Words after which a sentence almost never ends.
_CONTINUATION = {
    # fillers
    "um",
    "uh",
    "er",
    "erm",
    "hmm",
    "like",
    "basically",
    "actually",
    "so",
    "well",
    # conjunctions / relative words
    "and",
    "but",
    "or",
    "because",
    "since",
    "which",
    "that",
    "who",
    "where",
    "when",
    "while",
    "if",
    "then",
    "although",
    "though",
    # articles, prepositions, auxiliaries
    "a",
    "an",
    "the",
    "to",
    "of",
    "with",
    "for",
    "in",
    "on",
    "at",
    "by",
    "from",
    "into",
    "is",
    "was",
    "were",
    "are",
    "am",
    "be",
    "been",
    "i",
    "we",
    "my",
    "our",
    "it's",
    "its",
}
_SUBJECTS = {"i", "we", "they", "you", "he", "she"}
# Verbs that need an object: "I used" / "we built" are unfinished clauses.
_TRANSITIVE = {
    "used",
    "built",
    "chose",
    "made",
    "wrote",
    "added",
    "had",
    "got",
    "decided",
    "wanted",
    "needed",
    "tried",
    "created",
    "designed",
    "deployed",
    "set",
    "put",
    "took",
    "kept",
    "found",
    "started",
    "implemented",
    "picked",
    "learned",
    "use",
    "build",
    "choose",
    "make",
}
_PHRASE_CONTINUATION = ("you know", "kind of", "sort of", "i mean", "such as", "for example")
_WORD_RE = re.compile(r"[a-z']+")


@dataclass(frozen=True)
class EndpointConfig:
    base_silence_ms: int = 700
    extended_silence_ms: int = 1500
    min_speech_ms: int = 250


def sounds_unfinished(partial: str) -> bool:
    text = partial.strip().lower()
    if not text:
        return False
    if text.endswith((",", "-", ":", "...")):
        return True
    if text[-1] in ".?!":
        return False
    if text.endswith(_PHRASE_CONTINUATION):
        return True
    words = _WORD_RE.findall(text)
    if not words:
        return False
    if words[-1] == "so" and len(words) >= 2 and words[-2] in {"think", "hope", "guess", "believe"}:
        return False  # "I think so" is a complete answer
    if words[-1] in _CONTINUATION:
        return True
    return len(words) >= 2 and words[-2] in _SUBJECTS and words[-1] in _TRANSITIVE


def required_silence_ms(partial: str, cfg: EndpointConfig) -> int:
    return cfg.extended_silence_ms if sounds_unfinished(partial) else cfg.base_silence_ms


class EndpointEvent(StrEnum):
    SPEECH_STARTED = "speech_started"  # sustained speech began (also the barge-in trigger)
    END_OF_TURN = "end_of_turn"


class Endpointer:
    """Feed one VAD decision per audio frame; get events back."""

    def __init__(self, cfg: EndpointConfig | None = None) -> None:
        self.cfg = cfg or EndpointConfig()
        self.partial = ""
        self.speech_ms = 0.0  # length of the current speech run
        self.silence_ms = 0.0  # length of the current silence run
        self.in_turn = False  # sustained speech seen since the last end of turn
        self.end_detected_after_ms = 0.0  # silence length when the turn ended (for metrics)

    def update_partial(self, text: str) -> None:
        self.partial = text

    def feed(self, is_speech: bool, frame_ms: float) -> EndpointEvent | None:
        if is_speech:
            self.speech_ms += frame_ms
            self.silence_ms = 0.0
            if not self.in_turn and self.speech_ms >= self.cfg.min_speech_ms:
                self.in_turn = True
                return EndpointEvent.SPEECH_STARTED
            return None
        self.silence_ms += frame_ms
        if self.silence_ms >= 100:  # a short gap resets a run of noise
            self.speech_ms = 0.0
        if self.in_turn and self.silence_ms >= required_silence_ms(self.partial, self.cfg):
            self.in_turn = False
            self.end_detected_after_ms = self.silence_ms
            self.partial = ""
            return EndpointEvent.END_OF_TURN
        return None
