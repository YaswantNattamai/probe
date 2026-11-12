import uuid

import jwt
import pytest
from httpx import AsyncClient

from app.security import create_token, decode_token
from tests.conftest import register


async def test_register_sets_httponly_cookies_and_me_works(client: AsyncClient) -> None:
    r = await client.post("/auth/register", json={"email": "A@x.com", "password": "pw-123456"})
    assert r.status_code == 201
    assert r.json()["email"] == "a@x.com"
    set_cookie = ",".join(r.headers.get_list("set-cookie"))
    assert "probe_access=" in set_cookie and "HttpOnly" in set_cookie
    assert (await client.get("/auth/me")).json()["email"] == "a@x.com"


async def test_duplicate_email_rejected(client: AsyncClient) -> None:
    await register(client)
    r = await client.post(
        "/auth/register", json={"email": "a@example.com", "password": "another-pw"}
    )
    assert r.status_code == 409 and r.json()["error"]["code"] == "email_taken"


async def test_login_wrong_password_uses_generic_error(client: AsyncClient) -> None:
    await register(client)
    client.cookies.clear()
    bad = await client.post("/auth/login", json={"email": "a@example.com", "password": "nope-nope"})
    unknown = await client.post("/auth/login", json={"email": "z@z.com", "password": "nope-nope"})
    assert bad.status_code == unknown.status_code == 401
    assert bad.json() == unknown.json()
    ok = await client.post(
        "/auth/login", json={"email": "a@example.com", "password": "correct-horse-1"}
    )
    assert ok.status_code == 200


async def test_unauthenticated_request_rejected(client: AsyncClient) -> None:
    r = await client.get("/auth/me")
    assert r.status_code == 401 and r.json()["error"]["code"] == "unauthenticated"


async def test_refresh_token_cannot_be_used_as_access_token(client: AsyncClient) -> None:
    user = await register(client)
    client.cookies.clear()
    refresh = create_token(uuid.UUID(user["id"]), "refresh", 60)
    r = await client.get("/auth/me", headers={"Authorization": f"Bearer {refresh}"})
    assert r.status_code == 401


async def test_validation_errors_use_error_schema(client: AsyncClient) -> None:
    r = await client.post("/auth/register", json={"email": "not-an-email", "password": "x"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"


def test_token_type_claim_enforced() -> None:
    tok = create_token(uuid.uuid4(), "ws", 60, {"sid": "s1"})
    assert decode_token(tok, "ws")["sid"] == "s1"
    with pytest.raises(jwt.InvalidTokenError):
        decode_token(tok, "access")


async def test_refresh_cookie_path_uses_the_public_prefix(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Behind the /api proxy the browser calls /api/auth/refresh; a cookie scoped to
    /auth/refresh would never be sent, and sessions would die after 15 minutes."""
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "public_path_prefix", "/api")
    r = await client.post("/auth/register", json={"email": "p@x.com", "password": "pw-123456"})
    refresh = next(c for c in r.headers.get_list("set-cookie") if c.startswith("probe_refresh="))
    assert "Path=/api/auth/refresh" in refresh


async def test_expired_access_token_is_renewed_by_refresh(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.config import get_settings

    await register(client)
    monkeypatch.setattr(get_settings(), "access_token_ttl_s", -1)  # new access tokens are expired
    assert (await client.post("/auth/refresh")).status_code == 200
    client.cookies.delete("probe_access")
    assert (await client.get("/auth/me")).status_code == 401
    monkeypatch.setattr(get_settings(), "access_token_ttl_s", 900)
    assert (await client.post("/auth/refresh")).status_code == 200  # refresh cookie still valid
    assert (await client.get("/auth/me")).status_code == 200
