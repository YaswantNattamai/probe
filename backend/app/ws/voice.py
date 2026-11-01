"""Per-connection voice input: microphone audio -> VAD -> end-of-turn -> streaming STT.

    receive_loop --on_audio()--> VAD + Endpointer --(turn audio)--> stt_in queue
                                                                        |
    inbox <--("answer", final)-- stt_task <--TranscriptEvents-- STTProvider.stream()
    outbox <--transcript.partial (droppable)

While the interviewer is speaking (from speaking.start until the client reports
playback.finished, or a safety deadline) microphone audio is not turned into answers:
the browser's echo cancellation removes most of the interviewer's voice, and ignoring the
mic during playback guarantees the interviewer never "hears itself" (DECISIONS D21).
Barge-in (M4) will instead treat sustained speech during playback as an interruption.
"""

import asyncio
import logging
import time
import uuid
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
        submit_answer: Callable[[str, float, TurnTiming], Awaitable[None]],
        on_failure: Callable[[str], Awaitable[None]],
        vocabulary: list[str],
    ) -> None:
        self.send = send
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

    @property
    def interviewer_speaking(self) -> bool:
        if self.speaking_utterance is not None and time.monotonic() > self.speaking_deadline:
            self.speaking_utterance = None  # client never confirmed; don't block forever
        return self.speaking_utterance is not None

    # --- microphone audio (called from receive_loop) ------------------------------------------

    def on_audio(self, chunk: bytes) -> None:
        events = [
            ev
            for is_speech in self.splitter.push(chunk)
            if (ev := self.endpointer.feed(is_speech, self.splitter.frame_ms)) is not None
        ]
        if self.interviewer_speaking:
            # Keep VAD state warm but don't start turns while the interviewer talks (M3).
            self.endpointer.in_turn = False
            self.preroll.clear()
            return
        for ev in events:
            if ev == EndpointEvent.SPEECH_STARTED and not self.in_turn:
                self.in_turn = True
                self.turn_started_at = time.time()
                self.timing = TurnTiming(mode="voice")
                self.stt_in.put_nowait(bytes(self.preroll))
                self.preroll.clear()
        if self.in_turn:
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
                    self.endpointer.update_partial(event.text)
                    self.send(
                        {"type": "transcript.partial", "text": event.text, "_droppable": True}
                    )
                    continue
                timing, self.timing = self.timing, None
                text = event.text.strip()
                if not text:
                    continue  # noise that looked like speech
                timing = timing or TurnTiming(mode="voice")
                timing.final = time.perf_counter()
                await self.submit_answer(text, self.turn_started_at, timing)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - degrade to text mode, never end the session
            log.exception("speech recognition failed")
            await self.on_failure(f"{type(exc).__name__}: {exc}")


def new_turn_id() -> str:
    return f"v-{uuid.uuid4().hex}"
