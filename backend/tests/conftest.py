"""Test setup: a dedicated Postgres database and Redis DB, fake AI providers, clean state per test.

The environment variables MUST be set before anything imports `app`, because the
engine and settings are created at import time.
"""

import os
import tempfile

os.environ.update(
    {
        "APP_ENV": "test",
        "DATABASE_URL": "postgresql+asyncpg://probe:probe@localhost:5433/probe_test",
        "REDIS_URL": "redis://localhost:6379/15",
        "LLM_PROVIDER": "fake",
        "STT_PROVIDER": "fake",
        "TTS_PROVIDER": "fake",
        "STORAGE_DIR": tempfile.mkdtemp(prefix="probe-test-"),
        "PUBLIC_PATH_PREFIX": "",  # tests call the API directly, without the /api proxy
        "JOB_RETRY_DELAY_S": "0",  # retried jobs run again immediately in tests
        # Generous limits by default; tests of the limits themselves lower them explicitly.
        "SESSIONS_PER_HOUR": "100000",
        "WS_TOKENS_PER_10_MIN": "100000",
        "DAILY_INTERVIEW_MINUTES": "1000000",
        "DAILY_LLM_TOKENS": "1000000000",
    }
)
os.environ.setdefault("JWT_SECRET", "test-secret-test-secret-test-secret")

import asyncio  # noqa: E402
from collections.abc import AsyncIterator, Iterator  # noqa: E402

import asyncpg  # noqa: E402
import pytest  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.db import engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Base  # noqa: E402
from app.providers.fake_llm import FakeLLM  # noqa: E402
from app.providers.fake_speech import FakeSTT, FakeTTS  # noqa: E402
from app.providers.registry import get_llm  # noqa: E402
from app.providers.resilience import ResilientLLM  # noqa: E402
from app.redis_client import redis  # noqa: E402
from tests.wsclient import LiveServer  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
async def _database() -> AsyncIterator[None]:
    admin = await asyncpg.connect("postgresql://probe:probe@localhost:5433/probe")
    if not await admin.fetchval("SELECT 1 FROM pg_database WHERE datname = 'probe_test'"):
        await admin.execute("CREATE DATABASE probe_test")
    await admin.close()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    yield
    await engine.dispose()


@pytest.fixture(autouse=True)
async def _clean_state() -> None:
    # Close the previous test's sockets and let the server-side connections finish before
    # wiping the database (otherwise a lingering handler can write into a truncated table).
    from app.ws.gateway import ACTIVE_CONNECTIONS
    from tests.wsclient import close_all_sockets

    await close_all_sockets()

    for _ in range(100):
        if not ACTIVE_CONNECTIONS:
            break
        await asyncio.sleep(0.05)
    tables = ", ".join(t.name for t in Base.metadata.sorted_tables)
    async with engine.begin() as conn:
        await conn.execute(text(f"TRUNCATE {tables} CASCADE"))
    await redis.flushdb()


def make_client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    async with make_client() as c:
        yield c


async def register(c: AsyncClient, email: str = "a@example.com") -> dict[str, str]:
    r = await c.post("/auth/register", json={"email": email, "password": "correct-horse-1"})
    assert r.status_code == 201, r.text
    data: dict[str, str] = r.json()
    return data


@pytest.fixture
async def user_client(client: AsyncClient) -> AsyncClient:
    """A client that is already logged in as a@example.com."""
    await register(client)
    return client


@pytest.fixture
def fake_llm() -> Iterator[FakeLLM]:
    """The app's FakeLLM (inside its ResilientLLM wrapper), with a clean queue per test.
    Cleared again afterwards so unused scripted values can't leak into the next test."""
    llm = get_llm()
    assert isinstance(llm, ResilientLLM) and isinstance(llm.inner, FakeLLM)
    llm.inner._queued.clear()
    llm.inner.calls.clear()
    yield llm.inner
    llm.inner._queued.clear()


@pytest.fixture(scope="session")
async def live_server() -> AsyncIterator[LiveServer]:
    server = LiveServer()
    await server.start()
    yield server
    await server.stop()


async def ready_profile(c: AsyncClient) -> str:
    """Upload the sample resume and run the parse job. Returns the resume id."""
    from tests.helpers import RESUME_LINES, make_pdf, run_jobs

    r = await c.post(
        "/resumes", files={"file": ("cv.pdf", make_pdf(RESUME_LINES), "application/pdf")}
    )
    assert r.status_code == 202, r.text
    await run_jobs()
    resume_id: str = r.json()["id"]
    return resume_id


async def new_session(c: AsyncClient, **kw: object) -> dict[str, object]:
    body = {"interview_type": "project_deep_dive", "duration_minutes": 5, **kw}
    r = await c.post("/sessions", json=body)
    assert r.status_code == 201, r.text
    data: dict[str, object] = r.json()
    return data


@pytest.fixture
def fake_speech() -> tuple[FakeSTT, FakeTTS]:
    from app.providers.registry import get_stt, get_tts

    stt, tts = get_stt(), get_tts()
    assert isinstance(stt, FakeSTT) and isinstance(tts, FakeTTS)
    stt.script.clear()
    tts.spoken.clear()
    tts.fail_next = None
    return stt, tts
