"""WebSocket protocol v1 (documented in docs/PROTOCOL.md).

Every inbound JSON message is validated against these models; anything else is rejected
with a recoverable `error` event. Outbound messages are built by the `out_*` helpers so the
wire format is defined in one place.
"""

import struct
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, TypeAdapter

PROTOCOL_VERSION = 1
MAX_JSON_FRAME_BYTES = 16 * 1024
MAX_ANSWER_CHARS = 5000
MAX_AUDIO_FRAME_BYTES = 16_000  # 0.5 s of 16 kHz PCM16; clients send 20-40 ms frames


class SessionStart(BaseModel):
    type: Literal["session.start"]
    protocol_version: int
    mode: Literal["text", "voice"] = "text"


class UserText(BaseModel):
    type: Literal["user.text"]
    text: str = Field(min_length=1, max_length=MAX_ANSWER_CHARS)
    # Client-generated id. A resend after a reconnect reuses it, so a turn is never duplicated.
    client_turn_id: str = Field(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")


class SessionPause(BaseModel):
    type: Literal["session.pause"]


class SessionResume(BaseModel):
    type: Literal["session.resume"]


class SessionEnd(BaseModel):
    type: Literal["session.end"]


class Ping(BaseModel):
    type: Literal["ping"]


class PlaybackFinished(BaseModel):
    """Voice mode: the client finished playing an utterance (the interviewer stopped talking)."""

    type: Literal["playback.finished"]
    utterance_id: str = Field(min_length=32, max_length=32, pattern=r"^[0-9a-f]+$")


ClientMessage = Annotated[
    SessionStart | UserText | SessionPause | SessionResume | SessionEnd | Ping | PlaybackFinished,
    Field(discriminator="type"),
]
client_message = TypeAdapter[ClientMessage](ClientMessage)


# --- Server -> client ---------------------------------------------------------------------


def out_error(code: str, message: str, recoverable: bool) -> dict[str, Any]:
    return {"type": "error", "code": code, "message": message, "recoverable": recoverable}


def out_ready(
    status: str, remaining_s: float, duration_s: int, transcript: list[dict[str, Any]]
) -> dict[str, Any]:
    return {
        "type": "session.ready",
        "protocol_version": PROTOCOL_VERSION,
        "status": status,
        "remaining_s": round(remaining_s),
        "duration_s": duration_s,
        "transcript": transcript,
    }


def out_transcript_final(text: str, client_turn_id: str) -> dict[str, Any]:
    return {"type": "transcript.final", "text": text, "client_turn_id": client_turn_id}


def out_speaking_start(utterance_id: str, sample_rate: int | None = None) -> dict[str, Any]:
    """`sample_rate` is set in voice mode: the PCM16 audio frames that follow use it."""
    return {
        "type": "interviewer.speaking.start",
        "utterance_id": utterance_id,
        "sample_rate": sample_rate,
    }


def out_interviewer_text(utterance_id: str, text: str) -> dict[str, Any]:
    return {"type": "interviewer.text", "utterance_id": utterance_id, "text": text}


def out_speaking_end(utterance_id: str) -> dict[str, Any]:
    return {"type": "interviewer.speaking.end", "utterance_id": utterance_id}


def out_transcript_partial(text: str) -> dict[str, Any]:
    return {"type": "transcript.partial", "text": text}


def out_mode(mode: str, reason: str) -> dict[str, Any]:
    """The server switched input/output mode (e.g. voice -> text after an STT failure)."""
    return {"type": "session.mode", "mode": mode, "reason": reason}


# Server -> client audio frame: 24-byte header + PCM16 mono at the announced sample rate.
#   magic b"P" | version u8 | reserved u16 | seq u32 (LE) | utterance_id (16 raw UUID bytes)
# 24 bytes keeps the PCM payload 2-byte aligned for an Int16Array view in the browser.
AUDIO_HEADER = struct.Struct("<cBHI16s")
AUDIO_VERSION = 1


def audio_frame(utterance_id: str, seq: int, pcm16: bytes) -> bytes:
    return AUDIO_HEADER.pack(b"P", AUDIO_VERSION, 0, seq, bytes.fromhex(utterance_id)) + pcm16


def out_interrupted(utterance_id: str, heard: str) -> dict[str, Any]:
    """Barge-in acknowledged: stop playing this utterance. `heard` is what the server
    estimates the candidate heard; that is what the transcript records."""
    return {"type": "interviewer.interrupted", "utterance_id": utterance_id, "heard": heard}


def out_thinking() -> dict[str, Any]:
    return {"type": "interviewer.thinking"}


def out_timer(remaining_s: float, elapsed_s: float) -> dict[str, Any]:
    return {
        "type": "session.timer",
        "remaining_s": round(remaining_s),
        "elapsed_s": round(elapsed_s),
    }


def out_status(status: str) -> dict[str, Any]:
    return {"type": f"session.{status}"}  # session.paused / session.resumed


def out_ended(reason: str, report_id: str | None) -> dict[str, Any]:
    return {"type": "session.ended", "reason": reason, "report_id": report_id}
