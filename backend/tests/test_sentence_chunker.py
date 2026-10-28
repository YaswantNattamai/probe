from collections.abc import AsyncIterator

import pytest

from app.voice.sentence_chunker import SentenceChunker, sentences


def chunk(text: str, step: int = 3) -> list[str]:
    """Feed `text` in small pieces, like an LLM token stream."""
    c = SentenceChunker()
    out: list[str] = []
    for i in range(0, len(text), step):
        out += c.feed(text[i : i + step])
    return out + list(c.flush())


def test_splits_plain_sentences_as_they_complete() -> None:
    c = SentenceChunker()
    assert list(c.feed("Thanks for that answer. ")) == ["Thanks for that answer."]
    assert list(c.feed("How many users did you have")) == []
    assert list(c.feed("? ")) == ["How many users did you have?"]


@pytest.mark.parametrize(
    "text",
    [
        "We used a cache, e.g. Redis, for sessions.",
        "That was version 3.5 of the API, right?",
        "Dr. Rao reviewed the design with me.",
        "It handled about 2.5k requests per second.",
        "Something like Kafka vs. RabbitMQ would also work.",
        "I worked with J. Smith on the parser.",
    ],
)
def test_does_not_split_inside_abbreviations_numbers_or_initials(text: str) -> None:
    assert chunk(text) == [text]


def test_ellipsis_is_a_pause_not_an_end() -> None:
    assert chunk("So... what made you pick WebSockets? Tell me.") == [
        "So... what made you pick WebSockets?",
        "Tell me.",
    ]


def test_short_fragments_merge_with_the_next_sentence() -> None:
    assert chunk("Okay. Let's talk about LibraryBot next.") == [
        "Okay. Let's talk about LibraryBot next."
    ]


def test_closing_quotes_stay_with_their_sentence() -> None:
    assert chunk('You said "it was scalable." Can you quantify that?') == [
        'You said "it was scalable."',
        "Can you quantify that?",
    ]


def test_very_long_sentence_splits_at_a_clause_boundary() -> None:
    long = "I want to understand " + ", ".join(f"point number {i}" for i in range(30)) + "."
    parts = chunk(long)
    assert len(parts) > 1 and all(len(p) <= 230 for p in parts)
    assert " ".join(parts).replace(" ,", ",") == long


def test_flush_returns_unterminated_tail() -> None:
    assert chunk("Tell me more about the trade-offs") == ["Tell me more about the trade-offs"]


async def test_async_adapter() -> None:
    async def tokens() -> AsyncIterator[str]:
        for t in ["Great. ", "Now, why ", "Redis? ", "Be specific."]:
            yield t

    assert [s async for s in sentences(tokens())] == ["Great. Now, why Redis?", "Be specific."]
