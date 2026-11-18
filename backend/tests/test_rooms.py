"""Collaborative practice rooms: invites, guest join, real-time relay, archive on end (D39)."""

import asyncio
import json
from typing import Any

import pytest
from httpx import AsyncClient
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed

from app.redis_client import redis
from app.services import rooms as svc
from tests.conftest import make_client, register
from tests.wsclient import LiveServer

UPDATE, AWARENESS = bytes([svc.FRAME_UPDATE]), bytes([svc.FRAME_AWARENESS])


async def make_room(c: AsyncClient, title: str = "Graphs practice") -> dict[str, Any]:
    r = await c.post("/rooms", json={"title": title, "host_name": "Asha"})
    assert r.status_code == 201, r.text
    room: dict[str, Any] = r.json()
    return room


async def guest_token(invite: str, name: str = "Ravi") -> dict[str, Any]:
    async with make_client() as anon:
        r = await anon.post(f"/rooms/invite/{invite}/join", json={"name": name})
        assert r.status_code == 200, r.text
        data: dict[str, Any] = r.json()
        return data


async def ws_open(server: LiveServer, room_id: str, token: str) -> ClientConnection:
    return await connect(f"ws://127.0.0.1:{server.port}/ws/room/{room_id}?token={token}")


async def until_synced(ws: ClientConnection) -> list[bytes]:
    """Collect replayed binary frames until the room.synced message."""
    frames: list[bytes] = []
    while True:
        msg = await asyncio.wait_for(ws.recv(), 5)
        if isinstance(msg, bytes):
            frames.append(msg)
        elif json.loads(msg)["type"] == "room.synced":
            return frames


async def next_binary(ws: ClientConnection, timeout: float = 5) -> bytes:
    while True:
        msg = await asyncio.wait_for(ws.recv(), timeout)
        if isinstance(msg, bytes):
            return msg


async def test_room_lifecycle_and_access(user_client: AsyncClient) -> None:
    room = await make_room(user_client)
    assert room["status"] == "active" and len(room["invite_token"]) >= 24
    assert [r["id"] for r in (await user_client.get("/rooms")).json()] == [room["id"]]

    async with make_client() as anon:  # the invite page works without an account
        info = (await anon.get(f"/rooms/invite/{room['invite_token']}")).json()
        assert info == {"title": "Graphs practice", "host_name": "Asha", "status": "active"}
        assert (await anon.get("/rooms/invite/not-a-real-token")).status_code == 404
        assert (await anon.get(f"/rooms/{room['id']}")).status_code == 401

    guest = await guest_token(room["invite_token"])
    assert guest["role"] == "guest" and guest["name"] == "Ravi" and guest["room_id"] == room["id"]
    host = (await user_client.post(f"/rooms/{room['id']}/token")).json()
    assert host["role"] == "host" and host["name"] == "Asha"

    async with make_client() as other:
        await register(other, "bob@example.com")
        assert (await other.get(f"/rooms/{room['id']}")).status_code == 404
        assert (await other.post(f"/rooms/{room['id']}/end")).status_code == 404

    ended = (await user_client.post(f"/rooms/{room['id']}/end")).json()
    assert ended["status"] == "ended" and ended["ended_at"]
    async with make_client() as anon:
        r = await anon.post(f"/rooms/invite/{room['invite_token']}/join", json={"name": "Late"})
        assert r.status_code == 410
    assert (await user_client.post(f"/rooms/{room['id']}/token")).status_code == 410


async def test_edits_sync_live_and_replay_for_late_joiners(
    user_client: AsyncClient, live_server: LiveServer
) -> None:
    room = await make_room(user_client)
    host_tok = (await user_client.post(f"/rooms/{room['id']}/token")).json()["token"]
    guest = await guest_token(room["invite_token"])

    host = await ws_open(live_server, room["id"], host_tok)
    assert await until_synced(host) == []
    friend = await ws_open(live_server, room["id"], guest["token"])
    await until_synced(friend)

    await friend.send(UPDATE + b"edit-1")
    await friend.send(AWARENESS + b"cursor-at-3")
    assert await next_binary(host) == UPDATE + b"edit-1"  # relayed live
    assert await next_binary(host) == AWARENESS + b"cursor-at-3"
    await host.send(UPDATE + b"edit-2")
    assert await next_binary(friend) == UPDATE + b"edit-2"  # and the other way
    with pytest.raises(TimeoutError):
        await next_binary(host, timeout=0.3)  # no echo of the host's own change

    late = await ws_open(
        live_server, room["id"], (await guest_token(room["invite_token"], "Meena"))["token"]
    )
    # Late joiners replay every stored edit; presence is live only, never stored.
    assert await until_synced(late) == [UPDATE + b"edit-1", UPDATE + b"edit-2"]
    for ws in (host, friend, late):
        await ws.close()


async def test_ending_a_room_disconnects_everyone_and_archives_the_document(
    user_client: AsyncClient, live_server: LiveServer
) -> None:
    room = await make_room(user_client)
    guest = await guest_token(room["invite_token"])
    friend = await ws_open(live_server, room["id"], guest["token"])
    await until_synced(friend)
    await friend.send(UPDATE + b"final code")
    await asyncio.sleep(0.2)

    assert (await user_client.post(f"/rooms/{room['id']}/end")).status_code == 200
    got: list[Any] = []
    with pytest.raises(ConnectionClosed) as closed:
        while True:
            got.append(await asyncio.wait_for(friend.recv(), 5))
    assert {"type": "room.ended"} in [json.loads(m) for m in got if isinstance(m, str)]
    assert closed.value.rcvd is not None and closed.value.rcvd.code == 4409

    doc = (await user_client.get(f"/rooms/{room['id']}/document")).content
    assert svc.unpack(doc) == [b"final code"]  # archived in Postgres
    assert await redis.exists(svc.updates_key(room["id"])) == 0  # and gone from Redis

    rejoin = await ws_open(live_server, room["id"], guest["token"])  # token still valid, room isn't
    assert json.loads(await asyncio.wait_for(rejoin.recv(), 5)) == {"type": "room.ended"}


async def test_full_room_bad_tokens_and_oversized_frames(
    user_client: AsyncClient, live_server: LiveServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "room_max_participants", 2)
    monkeypatch.setattr(get_settings(), "room_max_frame_bytes", 1024)
    room = await make_room(user_client)
    other = await make_room(user_client, "Another room")
    a = await ws_open(
        live_server, room["id"], (await guest_token(room["invite_token"], "A"))["token"]
    )
    b = await ws_open(
        live_server, room["id"], (await guest_token(room["invite_token"], "B"))["token"]
    )
    await until_synced(a)
    await until_synced(b)

    async def rejected(token: str, room_id: str) -> tuple[str, int]:
        ws = await ws_open(live_server, room_id, token)
        msg = json.loads(await asyncio.wait_for(ws.recv(), 5))
        with pytest.raises(ConnectionClosed) as closed:
            await asyncio.wait_for(ws.recv(), 5)
        assert closed.value.rcvd is not None
        return msg["code"], closed.value.rcvd.code

    third = (await guest_token(room["invite_token"], "C"))["token"]
    assert await rejected(third, room["id"]) == ("room_full", 4429)
    wrong_room = (await guest_token(other["invite_token"], "D"))["token"]
    assert await rejected(wrong_room, room["id"]) == ("unauthorized", 4401)
    assert await rejected("garbage", room["id"]) == ("unauthorized", 4401)

    await a.send(UPDATE + b"x" * 2000)
    assert json.loads(await asyncio.wait_for(a.recv(), 5))["code"] == "frame_too_large"
    assert await redis.llen(svc.updates_key(room["id"])) == 0  # type: ignore[misc]

    await b.close()  # leaving frees the seat
    await asyncio.sleep(0.2)
    c = await ws_open(live_server, room["id"], third)
    await until_synced(c)
    for ws in (a, c):
        await ws.close()


async def test_deleting_a_room_removes_it_everywhere(user_client: AsyncClient) -> None:
    room = await make_room(user_client)
    assert (await user_client.delete(f"/rooms/{room['id']}")).status_code == 204
    assert (await user_client.get("/rooms")).json() == []
    async with make_client() as anon:
        assert (await anon.get(f"/rooms/invite/{room['invite_token']}")).status_code == 404


def test_archive_format_round_trips() -> None:
    updates = [b"", b"a", bytes(range(256)) * 3]
    assert svc.unpack(svc.pack(updates)) == updates
