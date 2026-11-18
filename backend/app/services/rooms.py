"""Collaborative practice rooms: storage and fan-out for a shared Yjs document (D39).

The server never interprets the document. Clients edit a Yjs CRDT; every change is a small
binary "update" that can be applied in any order and any number of times with the same
result. So the server only has to:
  - append each update to a per-room log (Redis list), so late joiners can replay it,
  - publish it on a per-room channel (Redis pub/sub), so every connection on every API
    process receives it,
  - when the room ends, archive the log in Postgres for the owner to review.
Presence (cursors, names) is relayed the same way but never stored.

Wire frames are binary: one type byte, then the payload.
"""

import struct
import uuid

from app.config import get_settings
from app.models import CollabRoom
from app.redis_client import redis

FRAME_UPDATE = 0  # Yjs document update (stored + relayed)
FRAME_AWARENESS = 1  # presence: cursor, selection, name, colour (relayed only)

SERVER_SENDER = b"server".ljust(32, b"-")  # sender id for control messages


def updates_key(room_id: uuid.UUID | str) -> str:
    return f"probe:room:{room_id}:updates"


def channel(room_id: uuid.UUID | str) -> str:
    return f"probe:room:{room_id}"


def presence_key(room_id: uuid.UUID | str) -> str:
    return f"probe:room:{room_id}:presence"


def pack(updates: list[bytes]) -> bytes:
    """Archive format: each update as a 4-byte big-endian length, then the bytes."""
    return b"".join(struct.pack(">I", len(u)) + u for u in updates)


def unpack(blob: bytes) -> list[bytes]:
    out, i = [], 0
    while i + 4 <= len(blob):
        (n,) = struct.unpack(">I", blob[i : i + 4])
        out.append(blob[i + 4 : i + 4 + n])
        i += 4 + n
    return out


async def live_updates(room_id: uuid.UUID) -> list[bytes]:
    return list(await redis.lrange(updates_key(room_id), 0, -1))  # type: ignore[misc]


async def document(room: CollabRoom) -> bytes:
    """The whole document as an archive: from Postgres once ended, else from the live log."""
    if room.status == "ended":
        return room.document or b""
    return pack(await live_updates(room.id))


async def publish_control(room_id: uuid.UUID, message: str) -> None:
    """A JSON control message for every connection in the room (e.g. the room ended)."""
    await redis.publish(channel(room_id), SERVER_SENDER + b"\x09" + message.encode())


async def archive_and_close(room: CollabRoom) -> None:
    """Move the live log into the room row and tell connected clients. Caller commits."""
    room.document = pack(await live_updates(room.id))
    await publish_control(room.id, '{"type":"room.ended"}')
    await redis.delete(updates_key(room.id), presence_key(room.id))


def max_updates() -> int:
    return get_settings().room_max_updates
