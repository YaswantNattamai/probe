"""FastAPI dependencies: DB session and the authenticated user."""

import uuid
from typing import Annotated

import jwt
from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.errors import AppError
from app.models import User
from app.security import decode_token

ACCESS_COOKIE = "probe_access"
REFRESH_COOKIE = "probe_refresh"

DB = Annotated[AsyncSession, Depends(get_db)]


async def current_user(request: Request, db: DB) -> User:
    """Authenticate from the access cookie, or `Authorization: Bearer` for non-browser clients."""
    token = request.cookies.get(ACCESS_COOKIE)
    auth = request.headers.get("authorization", "")
    if not token and auth.lower().startswith("bearer "):
        token = auth[7:]
    if not token:
        raise AppError(401, "unauthenticated", "Not logged in")
    try:
        claims = decode_token(token, "access")
    except jwt.InvalidTokenError as exc:
        raise AppError(401, "invalid_token", "Session expired or invalid") from exc
    user = await db.get(User, uuid.UUID(claims["sub"]))
    if user is None:
        raise AppError(401, "invalid_token", "User no longer exists")
    return user


CurrentUser = Annotated[User, Depends(current_user)]
