"""Collaborative practice rooms: create, invite, join (guests too), end, review (D39)."""

import secrets
import uuid
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, StringConstraints
from sqlalchemy import select

from app.config import get_settings
from app.deps import DB, CurrentUser
from app.errors import AppError, not_found
from app.models import CollabRoom
from app.security import create_token
from app.services import rooms as svc
from app.services.limits import check_rate

router = APIRouter(tags=["practice rooms"])

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class RoomCreate(BaseModel):
    title: Title = "Mock coding round"
    host_name: Name | None = None


class RoomOut(BaseModel):
    id: uuid.UUID
    title: str
    host_name: str
    status: str
    invite_token: str
    created_at: datetime
    ended_at: datetime | None
    seed_problem: str | None = None


class InviteOut(BaseModel):
    title: str
    host_name: str
    status: str


class JoinIn(BaseModel):
    name: Name


class RoomToken(BaseModel):
    room_id: uuid.UUID
    token: str
    expires_in: int
    role: Literal["host", "guest"]
    name: str
    title: str


def _out(r: CollabRoom) -> RoomOut:
    return RoomOut(
        id=r.id,
        title=r.title,
        host_name=r.host_name,
        status=r.status,
        invite_token=r.invite_token,
        created_at=r.created_at,
        ended_at=r.ended_at,
        seed_problem=r.seed_problem,
    )


def _token(
    room: CollabRoom, subject: uuid.UUID, name: str, role: Literal["host", "guest"]
) -> RoomToken:
    ttl = get_settings().room_token_ttl_s
    token = create_token(subject, "room", ttl, {"rid": str(room.id), "name": name, "role": role})
    return RoomToken(
        room_id=room.id, token=token, expires_in=ttl, role=role, name=name, title=room.title
    )


async def _owned(db: DB, room_id: uuid.UUID, user_id: uuid.UUID) -> CollabRoom:
    room = await db.get(CollabRoom, room_id)
    if room is None or room.owner_id != user_id:
        raise not_found("Room")
    return room


async def _by_invite(db: DB, invite_token: str) -> CollabRoom:
    room = await db.scalar(select(CollabRoom).where(CollabRoom.invite_token == invite_token))
    if room is None:
        raise not_found("Room")
    return room


@router.post("/rooms", status_code=201)
async def create_room(body: RoomCreate, user: CurrentUser, db: DB) -> RoomOut:
    await check_rate("rooms", user.id, get_settings().rooms_per_hour, 3600)
    room = CollabRoom(
        owner_id=user.id,
        title=body.title,
        host_name=body.host_name or user.email.split("@")[0][:40],
        invite_token=secrets.token_urlsafe(18),  # 144 bits: unguessable
        status="active",
    )
    db.add(room)
    await db.commit()
    await db.refresh(room)
    return _out(room)


@router.get("/rooms")
async def list_rooms(user: CurrentUser, db: DB) -> list[RoomOut]:
    rows = await db.scalars(
        select(CollabRoom)
        .where(CollabRoom.owner_id == user.id)
        .order_by(CollabRoom.created_at.desc())
        .limit(50)
    )
    return [_out(r) for r in rows]


@router.get("/rooms/{room_id}")
async def get_room(room_id: uuid.UUID, user: CurrentUser, db: DB) -> RoomOut:
    return _out(await _owned(db, room_id, user.id))


@router.post("/rooms/{room_id}/token")
async def host_token(room_id: uuid.UUID, user: CurrentUser, db: DB) -> RoomToken:
    """The owner's own token for the room's WebSocket (role: host)."""
    room = await _owned(db, room_id, user.id)
    if room.status != "active":
        raise AppError(410, "room_ended", "This room has ended")
    return _token(room, user.id, room.host_name, "host")


@router.post("/rooms/{room_id}/end")
async def end_room(room_id: uuid.UUID, user: CurrentUser, db: DB) -> RoomOut:
    room = await _owned(db, room_id, user.id)
    if room.status == "active":
        await svc.archive_and_close(room)
        room.status, room.ended_at = "ended", datetime.now(UTC)
        await db.commit()
    return _out(room)


@router.delete("/rooms/{room_id}", status_code=204)
async def delete_room(room_id: uuid.UUID, user: CurrentUser, db: DB) -> None:
    room = await _owned(db, room_id, user.id)
    if room.status == "active":
        await svc.archive_and_close(room)  # disconnects everyone and clears Redis
    await db.delete(room)
    await db.commit()


@router.get("/rooms/{room_id}/document")
async def room_document(room_id: uuid.UUID, user: CurrentUser, db: DB) -> Response:
    """The shared document (all edits), for reviewing a room after it ends."""
    room = await _owned(db, room_id, user.id)
    return Response(await svc.document(room), media_type="application/octet-stream")


# --- invite links (no account needed) ----------------------------------------------------------


@router.get("/rooms/invite/{invite_token}")
async def invite_info(invite_token: str, db: DB) -> InviteOut:
    room = await _by_invite(db, invite_token)
    return InviteOut(title=room.title, host_name=room.host_name, status=room.status)


@router.post("/rooms/invite/{invite_token}/join")
async def join_room(invite_token: str, body: JoinIn, request: Request, db: DB) -> RoomToken:
    """Join as a guest with just a display name. Rate-limited per client address, since a
    guest has no account; the token works for this one room only."""
    ip = request.client.host if request.client else "unknown"
    await check_rate("room_join", ip, get_settings().room_joins_per_10_min, 600)
    room = await _by_invite(db, invite_token)
    if room.status != "active":
        raise AppError(410, "room_ended", "This room has ended")
    return _token(room, uuid.uuid4(), body.name, "guest")
