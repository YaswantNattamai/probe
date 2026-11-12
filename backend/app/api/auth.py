"""Register / login / refresh / logout. Tokens travel only in httpOnly cookies."""

import uuid

import jwt
from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.config import get_settings
from app.deps import ACCESS_COOKIE, DB, REFRESH_COOKIE, CurrentUser
from app.errors import AppError
from app.models import User
from app.security import create_token, decode_token, hash_password, verify_password

router = APIRouter(prefix="/auth", tags=["auth"])


def refresh_cookie_path() -> str:
    """The browser only sends the refresh cookie to the refresh endpoint, at its PUBLIC path."""
    return f"{get_settings().public_path_prefix}/auth/refresh"


class Credentials(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class UserOut(BaseModel):
    id: uuid.UUID
    email: str


def _set_auth_cookies(response: Response, user_id: uuid.UUID) -> None:
    s = get_settings()
    secure = s.cookie_secure if s.cookie_secure is not None else s.app_env == "production"
    response.set_cookie(
        ACCESS_COOKIE,
        create_token(user_id, "access", s.access_token_ttl_s),
        max_age=s.access_token_ttl_s,
        httponly=True,
        secure=secure,
        samesite="lax",
    )
    response.set_cookie(
        REFRESH_COOKIE,
        create_token(user_id, "refresh", s.refresh_token_ttl_s),
        max_age=s.refresh_token_ttl_s,
        httponly=True,
        secure=secure,
        samesite="strict",
        path=refresh_cookie_path(),  # sent only to the refresh endpoint
    )


@router.post("/register", status_code=201)
async def register(body: Credentials, response: Response, db: DB) -> UserOut:
    user = User(email=body.email.lower(), password_hash=hash_password(body.password))
    db.add(user)
    try:
        await db.commit()
    except IntegrityError as exc:
        raise AppError(409, "email_taken", "An account with this email already exists") from exc
    _set_auth_cookies(response, user.id)
    return UserOut(id=user.id, email=user.email)


@router.post("/login")
async def login(body: Credentials, response: Response, db: DB) -> UserOut:
    user = await db.scalar(select(User).where(User.email == body.email.lower()))
    # The same error for an unknown email and a wrong password avoids leaking which emails exist.
    if user is None or not verify_password(user.password_hash, body.password):
        raise AppError(401, "bad_credentials", "Wrong email or password")
    _set_auth_cookies(response, user.id)
    return UserOut(id=user.id, email=user.email)


@router.post("/refresh")
async def refresh(request: Request, response: Response, db: DB) -> UserOut:
    token = request.cookies.get(REFRESH_COOKIE)
    if not token:
        raise AppError(401, "unauthenticated", "No refresh token")
    try:
        claims = decode_token(token, "refresh")
    except jwt.InvalidTokenError as exc:
        raise AppError(401, "invalid_token", "Refresh token expired or invalid") from exc
    user = await db.get(User, uuid.UUID(claims["sub"]))
    if user is None:
        raise AppError(401, "invalid_token", "User no longer exists")
    _set_auth_cookies(response, user.id)
    return UserOut(id=user.id, email=user.email)


@router.post("/logout", status_code=204)
async def logout(response: Response) -> None:
    response.delete_cookie(ACCESS_COOKIE)
    response.delete_cookie(REFRESH_COOKIE, path=refresh_cookie_path())


@router.get("/me")
async def me(user: CurrentUser) -> UserOut:
    return UserOut(id=user.id, email=user.email)
