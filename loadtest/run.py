"""Load test: N concurrent simulated voice interviews against one server instance.

Each simulated candidate registers, saves a profile and opens a voice session with an
always-on "microphone": real-time PCM16 frames (20 or 40 ms) stream continuously for the
whole session, silence by default, exactly like a browser with the mic on. Each turn
injects 2 s of "speech", waits for the interviewer's reply audio and acknowledges playback.

Run the server with fake AI providers so the test measures OUR server (WebSockets, VAD,
endpointing, queues, Postgres, Redis), not Gemini or the GPU:

    LLM_PROVIDER=fake STT_PROVIDER=fake TTS_PROVIDER=fake SESSIONS_PER_HOUR=100000 \
    WS_TOKENS_PER_10_MIN=100000 DAILY_INTERVIEW_MINUTES=10000000 \
    python -m uvicorn app.main:app --port 8001

    python ../loadtest/run.py --sessions 10 50 100 --server-pid <uvicorn pid>

Outputs loadtest/results/<n>.json (per-run summary).
"""

import argparse
import asyncio
import json
import random
import statistics
import time
import uuid
from pathlib import Path
from typing import Any

import asyncpg
import httpx
import numpy as np
import psutil
from websockets.asyncio.client import connect

ROOT = Path(__file__).resolve().parent
SR = 16_000
FRAME = 640  # bytes per frame; 20 ms by default, set by --frame-ms
TONE = (0.3 * np.sin(2 * np.pi * 220 * np.arange(2 * SR) / SR) * 32767).astype(np.int16).tobytes()
PROFILE = {
    "name": "Load Test",
    "projects": [
        {"name": "SketchGuess", "description": "Real-time drawing game", "tech_stack": ["WebSockets"]},
        {"name": "LibraryBot", "description": "Library chatbot", "tech_stack": ["Python"]},
    ],
    "skills": ["Python"],
}


def pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    return round(float(np.percentile(values, q)), 1)


class Candidate:
    def __init__(self, base: str, turns: int) -> None:
        self.base = base
        self.turns = turns
        self.session_id = ""
        self.token = ""
        self.client_latency_ms: list[float] = []
        self.error: str | None = None
        self.to_say: list[bytes] = []
        self.said: asyncio.Future[float] | None = None

    async def setup(self) -> None:
        async with httpx.AsyncClient(base_url=self.base, timeout=60) as c:
            email = f"load-{uuid.uuid4().hex[:10]}@example.com"
            r = await c.post("/auth/register", json={"email": email, "password": "load-test-pw"})
            r.raise_for_status()
            (await c.put("/profile", json=PROFILE)).raise_for_status()
            r = await c.post("/sessions", json={"interview_type": "project_deep_dive", "duration_minutes": 15})
            r.raise_for_status()
            self.session_id = r.json()["id"]
            self.token = (await c.post(f"/sessions/{self.session_id}/ws-token")).json()["token"]

    async def mic(self, ws: Any) -> None:
        """Like a real open microphone: streams frames continuously in real time, silence by
        default, the queued answer audio when the candidate 'speaks'."""
        start, n = time.perf_counter(), 0
        silence = bytes(FRAME)
        while True:
            frame = self.to_say.pop(0) if self.to_say else silence
            await ws.send(frame)
            if not self.to_say and frame is not silence and self.said is not None:
                self.said.set_result(time.perf_counter())  # last speech frame left the client
                self.said = None
            n += 1
            delay = start + n * FRAME / 2 / SR - time.perf_counter()
            if delay > 0:
                await asyncio.sleep(delay)

    async def speak(self, audio: bytes) -> float:
        """Queue an answer on the mic; returns when its last frame was sent (speech end)."""
        self.said = asyncio.get_running_loop().create_future()
        self.to_say = [audio[i : i + FRAME] for i in range(0, len(audio), FRAME)]
        return await self.said

    async def run(self, start_delay: float = 0.0) -> None:
        await asyncio.sleep(start_delay)
        url = self.base.replace("http", "ws") + f"/ws/interview/{self.session_id}?token={self.token}"
        try:
            async with connect(url, proxy=None, max_size=None, ping_interval=None) as ws:
                await ws.send(json.dumps({"type": "session.start", "protocol_version": 1, "mode": "voice"}))
                await self.until_spoken(ws)
                mic = asyncio.create_task(self.mic(ws))
                try:
                    for _ in range(self.turns):
                        speech_end = await self.speak(TONE)
                        first_audio = await self.until_spoken(ws)
                        self.client_latency_ms.append((first_audio - speech_end) * 1000)
                finally:
                    mic.cancel()
                await ws.send(json.dumps({"type": "session.end"}))
        except Exception as exc:  # noqa: BLE001 - record and keep the other sessions going
            self.error = f"{type(exc).__name__}: {exc}"[:200]

    async def until_spoken(self, ws: Any) -> float:
        """Wait for an utterance; return when its first audio frame arrived."""
        first_audio = None
        while True:
            msg = await asyncio.wait_for(ws.recv(), 60)
            if isinstance(msg, bytes):
                first_audio = first_audio or time.perf_counter()
                continue
            event = json.loads(msg)
            if event["type"] == "interviewer.speaking.end":
                await ws.send(json.dumps({"type": "playback.finished", "utterance_id": event["utterance_id"]}))
                return first_audio or time.perf_counter()
            if event["type"] == "error" and not event.get("recoverable", True):
                raise RuntimeError(event["code"])


async def sample(proc: psutil.Process, stop: asyncio.Event, out: dict[str, list[float]]) -> None:
    proc.cpu_percent(None)
    while not stop.is_set():
        await asyncio.sleep(0.5)
        out["cpu"].append(proc.cpu_percent(None))
        out["rss_mb"].append(proc.memory_info().rss / 2**20)


async def run_level(n: int, args: argparse.Namespace, proc: psutil.Process) -> dict[str, Any]:
    cands = [Candidate(args.base, args.turns) for _ in range(n)]
    for i in range(0, n, 10):  # setup is not measured; batch it to avoid a registration stampede
        await asyncio.gather(*(c.setup() for c in cands[i : i + 10]))
    await asyncio.sleep(1)
    idle_rss = proc.memory_info().rss / 2**20
    usage: dict[str, list[float]] = {"cpu": [], "rss_mb": []}
    client_usage: dict[str, list[float]] = {"cpu": [], "rss_mb": []}
    stop = asyncio.Event()
    sampler = asyncio.create_task(sample(proc, stop, usage))
    client_sampler = asyncio.create_task(sample(psutil.Process(), stop, client_usage))
    t0 = time.perf_counter()
    # stagger=0: everyone answers in lockstep (worst case, a thundering herd);
    # stagger>0: sessions start at random offsets, like independent real users.
    await asyncio.gather(*(c.run(random.uniform(0, args.stagger)) for c in cands))
    wall = time.perf_counter() - t0
    stop.set()
    await sampler
    await client_sampler

    db = await asyncpg.connect(args.db)
    rows = await db.fetch(
        """SELECT l.* FROM turn_latency l JOIN turns t ON t.id = l.turn_id
           WHERE t.session_id = ANY($1::uuid[])""",
        [uuid.UUID(c.session_id) for c in cands],
    )
    await db.close()
    # Server's own processing: everything after the deliberate end-of-speech silence.
    server_ms = [r["total_ms"] - (r["endpoint_ms"] or 0) for r in rows if r["total_ms"] is not None]
    client_ms = [x for c in cands for x in c.client_latency_ms]
    errors = [c.error for c in cands if c.error]
    busy_cpu = usage["cpu"][2:-2] or usage["cpu"]
    peak_rss = max(usage["rss_mb"], default=idle_rss)
    result = {
        "sessions": n,
        "turns_measured": len(server_ms),
        "errors": len(errors),
        "error_samples": errors[:3],
        "server_processing_ms": {"p50": pct(server_ms, 50), "p95": pct(server_ms, 95), "max": pct(server_ms, 100)},
        "client_voice_to_voice_ms": {"p50": pct(client_ms, 50), "p95": pct(client_ms, 95)},
        "endpoint_ms_p50": pct([r["endpoint_ms"] for r in rows if r["endpoint_ms"] is not None], 50),
        "cpu_percent_mean": round(statistics.mean(busy_cpu), 1) if busy_cpu else None,
        "cpu_percent_per_session": round(statistics.mean(busy_cpu) / n, 2) if busy_cpu else None,
        "rss_idle_mb": round(idle_rss, 1),
        "rss_peak_mb": round(peak_rss, 1),
        "rss_per_session_mb": round((peak_rss - idle_rss) / n, 2),
        "wall_s": round(wall, 1),
        # If the load generator is near 100% of a core, the numbers are client-bound.
        "loadgen_cpu_percent_mean": round(statistics.mean(client_usage["cpu"]), 1)
        if client_usage["cpu"]
        else None,
        "cpu_count": psutil.cpu_count(),
    }
    return result


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8001")
    ap.add_argument("--db", default="postgresql://probe:probe@localhost:5433/probe")
    ap.add_argument("--sessions", type=int, nargs="+", default=[10, 50, 100])
    ap.add_argument("--turns", type=int, default=3)
    ap.add_argument("--server-pid", type=int, required=True)
    ap.add_argument("--frame-ms", type=int, default=20, choices=[20, 40])
    ap.add_argument("--tag", default="")
    ap.add_argument("--stagger", type=float, default=0.0, help="random start offset range (s)")
    args = ap.parse_args()
    global FRAME
    FRAME = SR * 2 * args.frame_ms // 1000
    proc = psutil.Process(args.server_pid)
    out = ROOT / "results"
    out.mkdir(exist_ok=True)
    for n in args.sessions:
        result = await run_level(n, args, proc)
        result["frame_ms"] = args.frame_ms
        result["stagger_s"] = args.stagger
        (out / f"{n}{args.tag}.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(json.dumps(result), flush=True)
        await asyncio.sleep(3)


if __name__ == "__main__":
    asyncio.run(main())
