"""FastAPI application entrypoint."""

import asyncio
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response

from app import metrics
from app.api import auth, health, plans, reports, resumes, rooms, sessions
from app.config import get_settings
from app.db import engine
from app.errors import install_error_handlers
from app.jobs.queue import close_queue
from app.logging import configure_logging
from app.providers.registry import get_stt, get_tts
from app.redis_client import redis
from app.ws import gateway
from app.ws import rooms as room_ws


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    configure_logging()
    settings = get_settings()
    # Load local speech models before serving, so the first voice session doesn't stall.
    if settings.stt_provider == "whisper":
        await asyncio.to_thread(get_stt)
    if settings.tts_provider == "piper":
        await asyncio.to_thread(get_tts)
    yield
    await close_queue()
    await redis.aclose()
    await engine.dispose()


app = FastAPI(title="Probe", version="0.1.0", lifespan=lifespan)
install_error_handlers(app)


@app.middleware("http")
async def http_metrics(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    start = time.perf_counter()
    response = await call_next(request)
    # Label by route template (/sessions/{session_id}), never the raw path: bounded cardinality.
    route = getattr(request.scope.get("route"), "path", "unmatched")
    metrics.HTTP_REQUESTS.labels(request.method, route, str(response.status_code)).inc()
    metrics.HTTP_LATENCY.labels(request.method, route).observe(time.perf_counter() - start)
    return response


app.include_router(health.router)
app.include_router(auth.router)
app.include_router(resumes.router)
app.include_router(sessions.router)
app.include_router(reports.router)
app.include_router(gateway.router)
app.include_router(rooms.router)
app.include_router(plans.router)
app.include_router(room_ws.router)
