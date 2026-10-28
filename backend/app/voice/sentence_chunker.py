"""Turn a stream of LLM tokens into complete sentences for streaming TTS.

Speaking can start as soon as the FIRST sentence is complete instead of waiting for the
whole reply, which is the main lever on time-to-first-audio. A sentence ends at . ! or ?
followed by whitespace, except where that punctuation is clearly not a sentence end:
  - abbreviations / titles:   e.g.  i.e.  Dr.  vs.  etc.  U.S.
  - numbers:                  3.5   v2.0   (no whitespace after the dot, so never a split)
  - ellipses inside a thought: "so..." is treated as a pause, not an end
Very long sentences are also split at a comma or semicolon once they pass MAX_CHARS, so a
rambling LLM sentence can't delay the first audio indefinitely.
"""

import re
from collections.abc import AsyncIterator, Iterator

MIN_CHARS = 12  # don't send fragments like "Okay." on their own unless the stream ends
MAX_CHARS = 220

_ABBREVIATIONS = {
    "e.g",
    "i.e",
    "etc",
    "vs",
    "dr",
    "mr",
    "mrs",
    "ms",
    "prof",
    "sr",
    "jr",
    "st",
    "approx",
    "no",
    "fig",
    "inc",
    "ltd",
    "co",
    "u.s",
    "u.k",
    "a.m",
    "p.m",
}
_END_RE = re.compile(r"[.!?]+[\"')\]]*(?=\s)")


def _is_real_end(buffer: str, end: int) -> bool:
    """`end` is the index just past the terminal punctuation run."""
    punct_start = end
    while punct_start > 0 and buffer[punct_start - 1] in ".!?\"')]":
        punct_start -= 1
    run = buffer[punct_start:end]
    if run.startswith("..") and "!" not in run and "?" not in run:
        return False  # ellipsis: a pause, the speaker hasn't finished
    if "!" in run or "?" in run:
        return True
    word = re.search(r"([A-Za-z.]+)$", buffer[:punct_start])
    if word:
        token = word.group(1).lower().rstrip(".")
        if token in _ABBREVIATIONS:
            return False
        if len(token) == 1 and token.isalpha():
            return False  # initials such as "J. Smith"
    return True


class SentenceChunker:
    def __init__(self, min_chars: int = MIN_CHARS, max_chars: int = MAX_CHARS) -> None:
        self.buffer = ""
        self.min_chars = min_chars
        self.max_chars = max_chars

    def feed(self, token: str) -> Iterator[str]:
        """Add a token; yield every sentence that is now complete."""
        self.buffer += token
        while True:
            sentence = self._take_sentence()
            if sentence is None:
                return
            yield sentence

    def flush(self) -> Iterator[str]:
        """End of stream: whatever is left is the last sentence."""
        rest = self.buffer.strip()
        self.buffer = ""
        if rest:
            yield rest

    def _take_sentence(self) -> str | None:
        search_from = 0
        while True:
            m = _END_RE.search(self.buffer, search_from)
            if m is None:
                break
            end = m.end()
            if _is_real_end(self.buffer, end) and len(self.buffer[:end].strip()) >= self.min_chars:
                return self._cut(end)
            search_from = end
        if len(self.buffer) > self.max_chars:
            # Fall back to a clause boundary so long sentences still stream.
            cut = max(
                self.buffer.rfind(", ", 0, self.max_chars),
                self.buffer.rfind("; ", 0, self.max_chars),
            )
            if cut > self.min_chars:
                return self._cut(cut + 1)
        return None

    def _cut(self, end: int) -> str:
        sentence, self.buffer = self.buffer[:end].strip(), self.buffer[end:].lstrip()
        return sentence


async def sentences(tokens: AsyncIterator[str]) -> AsyncIterator[str]:
    """Async adapter: LLM token stream in, sentence stream out."""
    chunker = SentenceChunker()
    async for token in tokens:
        for s in chunker.feed(token):
            yield s
    for s in chunker.flush():
        yield s
