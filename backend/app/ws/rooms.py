"""WebSocket relay for collaborative practice rooms (D39).

One connection = three tasks:
  receive_loop  client -> Redis   (store document updates, publish updates and presence)
  relay_loop    Redis  -> client  (everything other connections published)
  send_loop     outbox -> socket  (the only writer to the socket)
plus a presence heartbeat that keeps the participant count honest.

Joining: subscribe to the room channel FIRST, then replay the stored log. An update published
in between arrives twice, which is harmless: applying a Yjs update twice is a no-op.
"""

import asyncio
import contextlib
import json
import logging
import time
import uuid
from typing import Any

import jwt
from fastapi import APIRouter, WebSocket
from starlette.websockets import WebSocketDisconnect

from app.config import get_settings
from app.db import SessionLocal
from app.models import CollabRoom
from app.redis_client import redis
from app.security import decode_token
from app.services import rooms as svc

router = APIRouter()
log = logging.getLogger(__name__)

CLOSE_UNAUTHORIZED = 4401
CLOSE_NOT_FOUND = 4404
CLOSE_ENDED = 4409
CLOSE_FULL = 4429
PRESENCE_TTL_S = 45
HEARTBEAT_S = 15
_CLOSE = object()


@router.websocket("/ws/room/{room_id}")
async def room_ws(ws: WebSocket, room_id: str, token: str = "") -> None:
    await ws.accept()
    try:
        claims = decode_token(token, "room")
        rid = uuid.UUID(room_id)
    except (jwt.InvalidTokenError, ValueError):
        await _reject(
            ws, CLOSE_UNAUTHORIZED, "unauthorized", "Your invite has expired. Join again."
        )
        return
    if claims.get("rid") != room_id:
        await _reject(ws, CLOSE_UNAUTHORIZED, "unauthorized", "This invite is for another room")
        return
    async with SessionLocal() as db:
        room = await db.get(CollabRoom, rid)
    if room is None:
        await _reject(ws, CLOSE_NOT_FOUND, "not_found", "Room not found")
        return
    if room.status != "active":
        await ws.send_json({"type": "room.ended"})
        await ws.close(CLOSE_ENDED)
        return
    conn = RoomConnection(ws, rid, claims)
    if not await conn.claim_seat():
        await _reject(ws, CLOSE_FULL, "room_full", "This room is full")
        return
    await conn.run()


async def _reject(ws: WebSocket, code: int, err: str, message: str) -> None:
    await ws.send_json({"type": "error", "code": err, "message": message})
    await ws.close(code)


class RoomConnection:
    def __init__(self, ws: WebSocket, room_id: uuid.UUID, claims: dict[str, Any]) -> None:
        self.ws = ws
        self.room_id = room_id
        self.conn_id = uuid.uuid4().hex.encode()  # 32 bytes: tags what this connection publishes
        self.name = str(claims.get("name", "Guest"))
        self.role = str(claims.get("role", "guest"))
        self.outbox: asyncio.Queue[Any] = asyncio.Queue()
        self.settings = get_settings()

    async def claim_seat(self) -> bool:
        """Presence is a sorted set of connection ids scored by last heartbeat, so a crashed
        server's connections age out instead of filling the room forever."""
        key, now = svc.presence_key(self.room_id), time.time()
        await redis.zremrangebyscore(key, 0, now - PRESENCE_TTL_S)
        if await redis.zcard(key) >= self.settings.room_max_participants:
            return False
        await redis.zadd(key, {self.conn_id: now})
        await redis.expire(key, self.settings.room_idle_ttl_s)
        return True

    async def run(self) -> None:
        pubsub = redis.pubsub()
        await pubsub.subscribe(svc.channel(self.room_id))  # before replay: no gap (see module doc)
        tasks = [
            asyncio.create_task(self.send_loop(), name="room_send"),
            asyncio.create_task(self.receive_loop(), name="room_receive"),
            asyncio.create_task(self.relay_loop(pubsub), name="room_relay"),
            asyncio.create_task(self.heartbeat_loop(), name="room_heartbeat"),
        ]
        try:
            for update in await svc.live_updates(self.room_id):
                self.outbox.put_nowait(bytes([svc.FRAME_UPDATE]) + update)
            self.outbox.put_nowait(
                {"type": "room.synced", "you": {"name": self.name, "role": self.role}}
            )
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            with contextlib.suppress(Exception):
                await asyncio.shield(redis.zrem(svc.presence_key(self.room_id), self.conn_id))
                await asyncio.shield(pubsub.aclose())  # type: ignore[no-untyped-call]

    async def send_loop(self) -> None:
        while True:
            msg = await self.outbox.get()
            if msg is _CLOSE:
                with contextlib.suppress(RuntimeError, WebSocketDisconnect):
                    await self.ws.close(CLOSE_ENDED)
                return
            if isinstance(msg, bytes):
                await self.ws.send_bytes(msg)
            else:
                await self.ws.send_json(msg)

    async def receive_loop(self) -> None:
        key, ch = svc.updates_key(self.room_id), svc.channel(self.room_id)
        while True:
            frame = await self.ws.receive()
            if frame["type"] == "websocket.disconnect":
                return
            data: bytes | None = frame.get("bytes")
            if data is None:
                text = frame.get("text") or ""
                with contextlib.suppress(ValueError):
                    if json.loads(text).get("type") == "ping":
                        self.outbox.put_nowait({"type": "pong"})
                continue
            if not data or len(data) > self.settings.room_max_frame_bytes:
                self.outbox.put_nowait(
                    {
                        "type": "error",
                        "code": "frame_too_large",
                        "message": "That change is too large",
                    }
                )
                continue
            kind = data[0]
            if kind == svc.FRAME_UPDATE:
                length = await redis.rpush(key, data[1:])  # type: ignore[misc]
                if length > svc.max_updates():
                    await redis.rpop(key)  # type: ignore[misc]
                    self.outbox.put_nowait(
                        {
                            "type": "error",
                            "code": "room_full",
                            "message": "This room has reached its size limit",
                        }
                    )
                    continue
                await redis.expire(key, self.settings.room_idle_ttl_s)
                await redis.publish(ch, self.conn_id + data)
            elif kind == svc.FRAME_AWARENESS:
                await redis.publish(ch, self.conn_id + data)

    async def relay_loop(self, pubsub: Any) -> None:
        while True:
            msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=30.0)
            if msg is None:
                continue
            raw: bytes = msg["data"]
            sender, body = raw[:32], raw[32:]
            if sender == self.conn_id or not body:
                continue  # our own change, already applied locally
            if sender == svc.SERVER_SENDER and body[0] == 0x09:
                self.outbox.put_nowait(json.loads(body[1:]))
                if json.loads(body[1:]).get("type") == "room.ended":
                    self.outbox.put_nowait(_CLOSE)
                continue
            self.outbox.put_nowait(body)

    async def heartbeat_loop(self) -> None:
        key = svc.presence_key(self.room_id)
        while True:
            await asyncio.sleep(HEARTBEAT_S)
            await redis.zadd(key, {self.conn_id: time.time()})
