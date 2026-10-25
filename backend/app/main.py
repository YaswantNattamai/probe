"""FastAPI application entrypoint."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import metrics  # noqa: F401 - registers Prometheus metrics at startup
from app.api import auth, health, reports, resumes, sessions
from app.db import engine
from app.errors import install_error_handlers
from app.jobs.queue import close_queue
from app.logging import configure_logging
from app.redis_client import redis
from app.ws import gateway


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    configure_logging()
    yield
    await close_queue()
    await redis.aclose()
    await engine.dispose()


app = FastAPI(title="Probe", version="0.1.0", lifespan=lifespan)
install_error_handlers(app)
app.include_router(health.router)
app.include_router(auth.router)
app.include_router(resumes.router)
app.include_router(sessions.router)
app.include_router(reports.router)
app.include_router(gateway.router)
