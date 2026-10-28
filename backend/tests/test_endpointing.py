import pytest

from app.voice.endpointing import (
    EndpointConfig,
    Endpointer,
    EndpointEvent,
    required_silence_ms,
    sounds_unfinished,
)

FRAME = 20.0  # ms


def run(e: Endpointer, pattern: list[tuple[bool, float]]) -> list[tuple[float, EndpointEvent]]:
    """pattern: (is_speech, duration_ms) segments. Returns (time_ms, event) pairs."""
    t, events = 0.0, []
    for speech, dur in pattern:
        for _ in range(int(dur / FRAME)):
            t += FRAME
            ev = e.feed(speech, FRAME)
            if ev:
                events.append((t, ev))
    return events


@pytest.mark.parametrize(
    "partial",
    [
        "so basically I used",
        "we chose Redis because",
        "it was, um",
        "the main problem was the",
        "and then, you know",
        "I worked on things such as",
    ],
)
def test_unfinished_clauses_extend_the_threshold(partial: str) -> None:
    assert sounds_unfinished(partial)
    assert required_silence_ms(partial, EndpointConfig()) == 1500


@pytest.mark.parametrize(
    "partial", ["I used Redis for caching.", "It handled about two thousand users", "Yes", ""]
)
def test_finished_thoughts_use_the_base_threshold(partial: str) -> None:
    assert required_silence_ms(partial, EndpointConfig()) == 700


def test_turn_ends_after_base_silence() -> None:
    e = Endpointer()
    e.update_partial("I used Redis for caching.")
    events = run(e, [(True, 1000), (False, 1000)])
    assert [ev for _, ev in events] == [EndpointEvent.SPEECH_STARTED, EndpointEvent.END_OF_TURN]
    assert events[1][0] == pytest.approx(1000 + 700)


def test_mid_thought_pause_does_not_end_the_turn() -> None:
    e = Endpointer()
    e.update_partial("so basically I used")
    events = run(e, [(True, 800), (False, 1200), (True, 600)])
    assert [ev for _, ev in events] == [EndpointEvent.SPEECH_STARTED]  # 1.2 s pause < 1.5 s


def test_short_noise_is_not_speech() -> None:
    e = Endpointer()
    events = run(e, [(True, 120), (False, 200), (True, 100), (False, 1000)])
    assert events == []  # coughs/clicks never start a turn or trigger barge-in


def test_sustained_speech_triggers_after_min_duration() -> None:
    e = Endpointer()
    events = run(e, [(True, 400)])
    assert events == [(260.0, EndpointEvent.SPEECH_STARTED)]


@pytest.mark.parametrize("partial", ["Yes I did", "I think so", "It worked", "We shipped it"])
def test_complete_short_answers_are_not_held_open(partial: str) -> None:
    assert not sounds_unfinished(partial)
