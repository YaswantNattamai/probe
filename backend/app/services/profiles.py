"""Versioned candidate profiles."""

import uuid

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import CandidateProfile as ProfileRow
from app.schemas.ai import CandidateProfile


async def latest_profile(db: AsyncSession, user_id: uuid.UUID) -> ProfileRow | None:
    stmt = (
        select(ProfileRow)
        .where(ProfileRow.user_id == user_id)
        .order_by(ProfileRow.version.desc())
        .limit(1)
    )
    return await db.scalar(stmt)


async def save_profile(
    db: AsyncSession,
    user_id: uuid.UUID,
    profile: CandidateProfile,
    origin: str,
    source_resume_id: uuid.UUID | None = None,
) -> ProfileRow:
    """Insert the next version. The (user_id, version) unique constraint makes concurrent
    saves safe: the loser retries with the following version number."""
    for _ in range(3):
        current = await db.scalar(
            select(func.max(ProfileRow.version)).where(ProfileRow.user_id == user_id)
        )
        row = ProfileRow(
            user_id=user_id,
            version=(current or 0) + 1,
            data=profile.model_dump(),
            origin=origin,
            source_resume_id=source_resume_id,
        )
        db.add(row)
        try:
            await db.commit()
            return row
        except IntegrityError:
            await db.rollback()
    raise RuntimeError("could not save profile after concurrent updates")
