"""Per-connection voice input: microphone audio -> VAD -> end-of-turn -> streaming STT.

    receive_loop --on_audio()--> VAD + Endpointer --(turn audio)--> stt_in queue
                                                                        |
    inbox <--("answer", final)-- stt_task <--TranscriptEvents-- STTProvider.stream()
    outbox <--transcript.partial (droppable)

While the interviewer is speaking (from speaking.start until the client reports
playback.finished, or a safety deadline), sustained candidate speech is a **barge-in**: the
gateway cancels/flushes the interviewer's utterance and the new speech becomes a normal turn.
Short noises never qualify (min 250 ms of speech), and the browser's echo cancellation keeps
the interviewer's own voice out of the mic (DECISIONS D22, D27).
"""

import asyncio
import logging
import time
import uuid
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

from app.providers.registry import get_stt, make_vad
from app.voice.endpointing import Endpointer, EndpointEvent
from app.voice.latency import TurnTiming
from app.voice.vad import FrameSplitter

log = logging.getLogger(__name__)

PREROLL_BYTES = 16_000 * 2 * 300 // 1000  # 300 ms: speech is confirmed ~250 ms after it starts
PLAYBACK_GRACE_S = 3.0


class VoiceInput:
    def __init__(
        self,
        send: Callable[[dict[str, Any]], None],
        submit_answer: Callable[[str, float, TurnTiming, dict[str, float]], Awaitable[None]],
        on_failure: Callable[[str], Awaitable[None]],
        vocabulary: list[str],
        on_barge_in: Callable[[str, float], None],
    ) -> None:
        self.send = send
        self.on_barge_in = on_barge_in
        self.submit_answer = submit_answer
        self.on_failure = on_failure
        self.vocabulary = vocabulary
        self.splitter = FrameSplitter(make_vad())
        self.endpointer = Endpointer()
        self.stt_in: asyncio.Queue[bytes] = asyncio.Queue()
        self.preroll = bytearray()
        self.in_turn = False
        self.turn_started_at = 0.0
        self.timing: TurnTiming | None = None
        self.speaking_utterance: str | None = None
        self.speaking_deadline = 0.0
        # Utterances whose end was sent to STT but whose final hasn't come back yet. The STT
        # consumes audio in order, so any partial arriving meanwhile belongs to an OLD
        # utterance and must not steer the endpointer for the current one.
        self.finals_pending = 0
        # Turns that ended but whose final transcript hasn't arrived, in order. Each carries
        # its own timing and speech stats, so a new turn can't overwrite the previous one's.
        self.ended: deque[tuple[float, TurnTiming, dict[str, float]]] = deque()
        self.speech_ms = 0.0  # speech inside the current turn (VAD frames)
        self.response_delay_s: float | None = None
        self.playback_done_at: float | None = None  # monotonic

    # --- interviewer playback state -----------------------------------------------------------

    def begin_speaking(self, utterance_id: str) -> None:
        self.speaking_utterance = utterance_id
        self.speaking_deadline = float("inf")  # until the audio length is known

    def audio_sent(self, utterance_id: str, audio_seconds: float) -> None:
        if self.speaking_utterance == utterance_id:
            self.speaking_deadline = time.monotonic() + audio_seconds + PLAYBACK_GRACE_S

    def playback_finished(self, utterance_id: str) -> None:
        if self.speaking_utterance == utterance_id:
            self.speaking_utterance = None
            self.playback_done_at = time.monotonic()

    @property
    def interviewer_speaking(self) -> bool:
        if self.speaking_utterance is not None and time.monotonic() > self.speaking_deadline:
            self.speaking_utterance = None  # client never confirmed; don't block forever
        return self.speaking_utterance is not None

    # --- microphone audio (called from receive_loop) ------------------------------------------

    def on_audio(self, chunk: bytes) -> None:
        events = []
        for is_speech in self.splitter.push(chunk):
            if is_speech and self.in_turn:
                self.speech_ms += self.splitter.frame_ms
            ev = self.endpointer.feed(is_speech, self.splitter.frame_ms)
            if ev is not None:
                events.append(ev)
        for ev in events:
            if ev == EndpointEvent.SPEECH_STARTED and not self.in_turn:
                if self.interviewer_speaking:
                    # Barge-in: sustained speech (>= min_speech_ms, so not a cough) while the
                    # interviewer talks. Speech began min_speech_ms before it was confirmed.
                    uid = self.speaking_utterance
                    self.speaking_utterance = None
                    assert uid is not None
                    began = time.monotonic() - self.endpointer.cfg.min_speech_ms / 1000
                    self.on_barge_in(uid, began)
                began = time.monotonic() - self.endpointer.cfg.min_speech_ms / 1000
                self.response_delay_s = (
                    began - self.playback_done_at if self.playback_done_at is not None else None
                )
                self.playback_done_at = None
                self.speech_ms = float(self.endpointer.cfg.min_speech_ms)
                self.in_turn = True
                self.turn_started_at = time.time()
                self.timing = TurnTiming(mode="voice")
                self.endpointer.update_partial("")
                if self.preroll:  # never send b"": it is the end-of-utterance marker
                    self.stt_in.put_nowait(bytes(self.preroll))  # keep the first syllables
                self.preroll.clear()
        if self.in_turn and chunk:
            self.stt_in.put_nowait(chunk)
        else:
            self.preroll.extend(chunk)
            del self.preroll[:-PREROLL_BYTES]
        if EndpointEvent.END_OF_TURN in events and self.in_turn:
            now = time.perf_counter()
            assert self.timing is not None
            self.timing.speech_end = now - self.endpointer.end_detected_after_ms / 1000
            self.timing.endpoint = now
            self.in_turn = False
            speech: dict[str, float] = {"speech_s": round(self.speech_ms / 1000, 2)}
            if self.response_delay_s is not None:
                speech["response_delay_s"] = round(max(0.0, self.response_delay_s), 2)
            self.ended.append((self.turn_started_at, self.timing, speech))
            self.finals_pending += 1
            self.stt_in.put_nowait(b"")  # end of utterance -> final transcript

    # --- STT task ------------------------------------------------------------------------------

    async def _audio(self) -> AsyncIterator[bytes]:
        while True:
            yield await self.stt_in.get()

    async def run(self) -> None:
        """Long-running: consumes STT events for the whole connection."""
        try:
            stt = await asyncio.to_thread(get_stt)  # first use may load the model
            async for event in stt.stream(self._audio(), vocabulary=self.vocabulary):
                if not event.is_final:
                    if self.finals_pending:
                        continue  # a late caption of an utterance that already ended
                    self.endpointer.update_partial(event.text)
                    self.send(
                        {"type": "transcript.partial", "text": event.text, "_droppable": True}
                    )
                    continue
                self.finals_pending = max(0, self.finals_pending - 1)
                started_at, timing, speech = (
                    self.ended.popleft() if self.ended else (time.time(), None, {})
                )
                text = event.text.strip()
                if not text:
                    continue  # noise that looked like speech
                timing = timing or TurnTiming(mode="voice")
                timing.final = time.perf_counter()
                await self.submit_answer(text, started_at, timing, speech)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - degrade to text mode, never end the session
            log.exception("speech recognition failed")
            await self.on_failure(f"{type(exc).__name__}: {exc}")


def new_turn_id() -> str:
    return f"v-{uuid.uuid4().hex}"
