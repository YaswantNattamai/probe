"""A live uvicorn server inside the test event loop, plus a small WebSocket test client."""

import asyncio
import json
import uuid
from typing import Any

import uvicorn
from httpx import AsyncClient
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed

from app.main import app


class LiveServer:
    def __init__(self) -> None:
        # lifespan off: the app's shutdown hook would close the shared Redis/DB pools.
        config = uvicorn.Config(app, host="127.0.0.1", port=0, lifespan="off", log_level="warning")
        self.server = uvicorn.Server(config)
        self.task: asyncio.Task[None] | None = None
        self.port = 0

    async def start(self) -> None:
        self.task = asyncio.create_task(self.server.serve())
        while not self.server.started:
            await asyncio.sleep(0.01)
        self.port = self.server.servers[0].sockets[0].getsockname()[1]

    async def stop(self) -> None:
        self.server.should_exit = True
        if self.task:
            await self.task


class WS:
    def __init__(self, conn: ClientConnection) -> None:
        self.conn = conn
        self.events: list[dict[str, Any]] = []
        self.audio: list[bytes] = []

    async def send(self, msg: dict[str, Any] | str) -> None:
        await self.conn.send(msg if isinstance(msg, str) else json.dumps(msg))

    async def recv(self, timeout: float = 5.0) -> dict[str, Any]:
        """Next JSON event. Binary audio frames are collected in `self.audio` on the way."""
        while True:
            raw = await asyncio.wait_for(self.conn.recv(), timeout)
            if isinstance(raw, bytes):
                self.audio.append(raw)
                continue
            msg: dict[str, Any] = json.loads(raw)
            self.events.append(msg)
            return msg

    async def until(self, *types: str, timeout: float = 10.0) -> list[dict[str, Any]]:
        """Receive until an event of one of `types` arrives; return everything received."""
        got: list[dict[str, Any]] = []
        while True:
            msg = await self.recv(timeout)
            got.append(msg)
            if msg["type"] in types:
                return got

    async def answer(self, text: str, turn_id: str | None = None) -> list[dict[str, Any]]:
        await self.send(
            {"type": "user.text", "text": text, "client_turn_id": turn_id or uuid.uuid4().hex}
        )
        return await self.until("interviewer.speaking.end", "session.paused", "error")

    async def closed_code(self, timeout: float = 5.0) -> int | None:
        try:
            while True:
                await asyncio.wait_for(self.conn.recv(), timeout)
        except ConnectionClosed as exc:
            return exc.rcvd.code if exc.rcvd else None


async def open_ws(server: LiveServer, client: AsyncClient, session_id: str) -> WS:
    token = (await client.post(f"/sessions/{session_id}/ws-token")).json()["token"]
    return await open_ws_with_token(server, session_id, token)


OPEN_SOCKETS: list[WS] = []  # closed automatically after each test (conftest)


async def open_ws_with_token(server: LiveServer, session_id: str, token: str) -> WS:
    url = f"ws://127.0.0.1:{server.port}/ws/interview/{session_id}?token={token}"
    ws = WS(await connect(url, proxy=None))
    OPEN_SOCKETS.append(ws)
    return ws


async def close_all_sockets() -> None:
    while OPEN_SOCKETS:
        await OPEN_SOCKETS.pop().conn.close()


def said(events: list[dict[str, Any]]) -> list[str]:
    """Interviewer utterances, each joined from its sentence-by-sentence captions."""
    by_id: dict[str, list[str]] = {}
    for e in events:
        if e["type"] == "interviewer.text":
            by_id.setdefault(e["utterance_id"], []).append(e["text"])
    return [" ".join(parts) for parts in by_id.values()]
