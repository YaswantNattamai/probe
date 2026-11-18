"""Password hashing and JWT helpers.

Three token kinds share one signing key, and each carries a `typ` claim so a token
of one kind can never be used as another:
  access  - short-lived, authenticates REST calls (httpOnly cookie)
  refresh - long-lived, only accepted by POST /auth/refresh (httpOnly cookie, narrow path)
  ws      - ~60 s, single purpose: open the WebSocket for one specific session
  room    - a few hours, one practice room only; also issued to guests (no account), so the
            subject is a random guest id and the token carries the display name (D39)
"""

import time
import uuid
from typing import Any, Literal

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError

from app.config import get_settings

TokenType = Literal["access", "refresh", "ws", "room"]
_hasher = PasswordHasher()
_ALGO = "HS256"


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except VerificationError:
        return False


def create_token(
    user_id: uuid.UUID, typ: TokenType, ttl_s: int, extra: dict[str, Any] | None = None
) -> str:
    now = int(time.time())
    claims: dict[str, Any] = {
        "sub": str(user_id),
        "typ": typ,
        "iat": now,
        "exp": now + ttl_s,
        "jti": uuid.uuid4().hex,
    }
    if extra:
        claims.update(extra)
    return jwt.encode(claims, get_settings().jwt_secret, algorithm=_ALGO)


def decode_token(token: str, expected: TokenType) -> dict[str, Any]:
    """Return the claims, or raise jwt.InvalidTokenError (expired, bad signature, wrong type)."""
    claims: dict[str, Any] = jwt.decode(
        token, get_settings().jwt_secret, algorithms=[_ALGO], options={"require": ["exp", "sub"]}
    )
    if claims.get("typ") != expected:
        raise jwt.InvalidTokenError("wrong token type")
    return claims
