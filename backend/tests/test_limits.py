"""Rate limits, daily minute/token caps and cost tracking (spec 12)."""

import uuid

import pytest
from httpx import AsyncClient

from app.config import get_settings
from app.services.limits import add_tokens, cost_usd
from tests.conftest import new_session, ready_profile
from tests.wsclient import LiveServer, open_ws


@pytest.fixture
def limits(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    return monkeypatch


async def test_session_creation_is_rate_limited(
    user_client: AsyncClient, limits: pytest.MonkeyPatch
) -> None:
    await ready_profile(user_client)
    limits.setattr(get_settings(), "sessions_per_hour", 2)
    await new_session(user_client)
    await new_session(user_client)
    r = await user_client.post(
        "/sessions", json={"interview_type": "project_deep_dive", "duration_minutes": 5}
    )
    assert r.status_code == 429 and r.json()["error"]["code"] == "rate_limited"


async def test_daily_minutes_are_reserved_and_capped(
    user_client: AsyncClient, limits: pytest.MonkeyPatch
) -> None:
    await ready_profile(user_client)
    limits.setattr(get_settings(), "daily_interview_minutes", 12)
    await new_session(user_client, duration_minutes=5)
    await new_session(user_client, duration_minutes=5)
    r = await user_client.post(
        "/sessions", json={"interview_type": "project_deep_dive", "duration_minutes": 5}
    )
    assert r.status_code == 429 and r.json()["error"]["code"] == "daily_minutes_exceeded"
    assert "2 min left" in r.json()["error"]["message"]


async def test_unused_minutes_are_refunded_when_a_session_ends(
    user_client: AsyncClient, live_server: LiveServer, limits: pytest.MonkeyPatch
) -> None:
    await ready_profile(user_client)
    limits.setattr(get_settings(), "daily_interview_minutes", 10)
    sid = str((await new_session(user_client, duration_minutes=10))["id"])
    ws = await open_ws(live_server, user_client, sid)
    await ws.send({"type": "session.start", "protocol_version": 1})
    await ws.until("interviewer.speaking.end")
    await ws.send({"type": "session.end"})
    await ws.until("session.ended")
    await new_session(user_client, duration_minutes=5)  # fits again: ~9 minutes came back


async def test_token_cap_blocks_new_sessions_and_wraps_up_live_ones(
    user_client: AsyncClient, live_server: LiveServer, limits: pytest.MonkeyPatch
) -> None:
    await ready_profile(user_client)
    sid = str((await new_session(user_client))["id"])
    ws = await open_ws(live_server, user_client, sid)
    await ws.send({"type": "session.start", "protocol_version": 1})
    await ws.until("interviewer.speaking.end")

    me = (await user_client.get("/auth/me")).json()
    await add_tokens(uuid.UUID(me["id"]), get_settings().daily_llm_tokens)  # budget exhausted

    await ws.send(
        {"type": "user.text", "text": "It was a nice project.", "client_turn_id": uuid.uuid4().hex}
    )
    events = await ws.until("session.ended")
    assert any(e["type"] == "error" and e["code"] == "daily_tokens_exceeded" for e in events)
    assert events[-1]["reason"] == "daily_limit"
    r = await user_client.post("/sessions", json={"interview_type": "project_deep_dive"})
    assert r.status_code == 429 and r.json()["error"]["code"] == "daily_tokens_exceeded"


async def test_session_tracks_tokens_and_cost(
    user_client: AsyncClient, live_server: LiveServer, limits: pytest.MonkeyPatch
) -> None:
    await ready_profile(user_client)
    limits.setattr(get_settings(), "llm_price_input_per_m", 0.10)
    limits.setattr(get_settings(), "llm_price_output_per_m", 0.40)
    sid = str((await new_session(user_client))["id"])
    ws = await open_ws(live_server, user_client, sid)
    await ws.send({"type": "session.start", "protocol_version": 1})
    await ws.until("interviewer.speaking.end")
    await ws.answer("It was a nice project and I worked on it.")
    detail = (await user_client.get(f"/sessions/{sid}")).json()
    assert detail["llm_input_tokens"] > 0 and detail["llm_output_tokens"] > 0
    expected = cost_usd(detail["llm_input_tokens"], detail["llm_output_tokens"])
    assert detail["llm_cost_usd"] == expected > 0


async def test_ws_token_issuing_is_rate_limited(
    user_client: AsyncClient, limits: pytest.MonkeyPatch
) -> None:
    await ready_profile(user_client)
    sid = str((await new_session(user_client))["id"])
    limits.setattr(get_settings(), "ws_tokens_per_10_min", 3)
    codes = [(await user_client.post(f"/sessions/{sid}/ws-token")).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]
