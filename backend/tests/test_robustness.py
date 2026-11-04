"""Task-leak and backpressure guarantees (spec 4, 6.5, 13.1)."""

import asyncio
from typing import Any

from httpx import AsyncClient

from app.redis_client import redis
from app.ws import gateway
from app.ws.gateway import ACTIVE_CONNECTIONS, InterviewConnection
from tests.conftest import new_session, ready_profile
from tests.wsclient import LiveServer, open_ws

PIPELINE_TASKS = {
    "receive_loop",
    "engine_loop",
    "timer_loop",
    "send_loop",
    "takeover_loop",
    "voice_task",
    "llm_task",
    "tts_task",
}


def pipeline_tasks() -> list[asyncio.Task[Any]]:
    return [t for t in asyncio.all_tasks() if t.get_name() in PIPELINE_TASKS and not t.done()]


def redis_in_use() -> int:
    return len(redis.connection_pool._in_use_connections)  # type: ignore[attr-defined]


async def test_no_tasks_or_connections_leak_after_100_sessions(
    user_client: AsyncClient, live_server: LiveServer
) -> None:
    await ready_profile(user_client)
    baseline = redis_in_use()

    async def one(i: int) -> None:
        sid = str((await new_session(user_client))["id"])
        ws = await open_ws(live_server, user_client, sid)
        mode = "voice" if i % 2 else "text"
        await ws.send({"type": "session.start", "protocol_version": 1, "mode": mode})
        if i % 3 == 0:
            await ws.until("interviewer.speaking.start")  # close mid-utterance
        else:
            await ws.until("interviewer.speaking.end")
            if mode == "text":
                await ws.answer("It was a nice project and I worked on it.")
        await ws.conn.close()

    for batch in range(10):
        await asyncio.gather(*(one(batch * 10 + i) for i in range(10)))

    for _ in range(200):
        if not ACTIVE_CONNECTIONS and not pipeline_tasks():
            break
        await asyncio.sleep(0.05)
    assert not ACTIVE_CONNECTIONS, f"{len(ACTIVE_CONNECTIONS)} connections never shut down"
    leaked = sorted(t.get_name() for t in pipeline_tasks())
    assert leaked == [], f"leaked tasks: {leaked}"
    assert redis_in_use() <= baseline, "redis connections (e.g. pub/sub) leaked"


class SlowSocket:
    """A client that reads slowly: each JSON send takes 5 ms."""

    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_json(self, msg: dict[str, Any]) -> None:
        await asyncio.sleep(0.005)
        self.sent.append(msg)

    async def send_bytes(self, data: bytes) -> None:
        await asyncio.sleep(0.005)

    async def close(self, code: int = 1000) -> None:
        return None


async def test_backpressure_drops_stale_partials_never_finals() -> None:
    sock = SlowSocket()
    conn = InterviewConnection(sock, "backpressure-test")  # type: ignore[arg-type]
    sender = asyncio.create_task(conn.send_loop())
    for i in range(300):
        conn.send({"type": "transcript.partial", "text": f"partial {i}", "_droppable": True})
    conn.send(
        {"type": "transcript.final", "text": "the whole answer", "client_turn_id": "abcdefgh"}
    )
    conn.send({"type": "session.paused"})
    for _ in range(400):
        if any(m["type"] == "session.paused" for m in sock.sent):
            break
        await asyncio.sleep(0.01)
    sender.cancel()

    kinds = [m["type"] for m in sock.sent]
    assert kinds[-2:] == ["transcript.final", "session.paused"]  # never dropped, order kept
    partials = kinds.count("transcript.partial")
    assert 0 < partials < 300 - gateway.MAX_QUEUED_PARTIALS  # most stale captions were skipped
    assert all("_droppable" not in m for m in sock.sent)  # internal flag never leaks out
