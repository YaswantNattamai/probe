"""Record LLM usage on the session row and the user's daily counter (for cost caps)."""

import uuid

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import InterviewSession
from app.providers.base import Usage
from app.services.limits import add_tokens


async def record_usage(
    db: AsyncSession, session_id: uuid.UUID, user_id: uuid.UUID, usage: Usage
) -> None:
    if not usage.total:
        return
    await db.execute(
        update(InterviewSession)
        .where(InterviewSession.id == session_id)
        .values(
            llm_tokens_used=InterviewSession.llm_tokens_used + usage.total,
            llm_input_tokens=InterviewSession.llm_input_tokens + usage.input_tokens,
            llm_output_tokens=InterviewSession.llm_output_tokens + usage.output_tokens,
        )
    )
    await db.commit()
    await add_tokens(user_id, usage.total)
