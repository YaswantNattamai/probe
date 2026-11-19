"""ARQ worker. Run with:  python -m arq app.jobs.worker.WorkerSettings"""

import logging
import uuid
from typing import Any, ClassVar

from arq import Retry

from app.config import get_settings
from app.db import SessionLocal
from app.engine.prompts import parse_resume_messages
from app.jobs.queue import redis_settings
from app.logging import configure_logging
from app.models import Resume
from app.providers.base import ProviderError
from app.providers.registry import get_llm
from app.schemas.ai import CandidateProfile
from app.services.profiles import save_profile
from app.services.reports import generate_report as build_report

log = logging.getLogger(__name__)


# A free-tier AI service can be overloaded (503) for a minute or two. Background jobs have no
# latency budget, so they re-queue with a growing delay before giving up (D34).
JOB_MAX_TRIES = 4


def _retry_later(ctx: dict[str, Any]) -> Retry:
    return Retry(defer=get_settings().job_retry_delay_s * ctx.get("job_try", 1))


def _may_retry(ctx: dict[str, Any]) -> bool:
    return int(ctx.get("job_try", 1)) < JOB_MAX_TRIES


async def parse_resume(ctx: dict[str, Any], resume_id: str) -> str:
    """Resume text -> structured CandidateProfile (saved as a new 'parsed' profile version)."""
    async with SessionLocal() as db:
        resume = await db.get(Resume, uuid.UUID(resume_id))
        if resume is None or resume.status == "done":
            return "skipped"  # deleted meanwhile, or a duplicate delivery
        resume.status = "processing"
        await db.commit()
        try:
            profile = await get_llm().structured(
                parse_resume_messages(resume.extracted_text or ""), CandidateProfile
            )
        except Exception as exc:  # noqa: BLE001 - any failure must reach the user, never hang
            if isinstance(exc, ProviderError) and exc.retryable and _may_retry(ctx):
                log.warning(
                    "resume parse will retry", extra={"resume_id": resume_id, "err": str(exc)}
                )
                resume.status = "pending"
                await db.commit()
                raise _retry_later(ctx) from exc
            # ProviderError has already been retried by the provider wrapper. Anything else is
            # a bug or misconfiguration that retrying won't fix. Either way the resume must
            # end in a terminal state so the UI stops waiting.
            if isinstance(exc, ProviderError):
                log.warning("resume parse failed", extra={"resume_id": resume_id, "err": str(exc)})
            else:
                log.exception("resume parse crashed", extra={"resume_id": resume_id})
            resume.status = "failed"
            resume.error = "The AI service could not read your resume. Please try again later."
            await db.commit()
            return "failed"
        await save_profile(db, resume.user_id, profile, origin="parsed", source_resume_id=resume.id)
        resume.status = "done"
        await db.commit()
        return "done"


async def generate_report(ctx: dict[str, Any], report_id: str) -> str:
    """Score the interview, compute delivery metrics and write "say it better" rewrites."""
    result = await build_report(uuid.UUID(report_id), may_retry=_may_retry(ctx))
    if result == "retry":
        raise _retry_later(ctx)
    return result


async def run_coach(ctx: dict[str, Any], run_id: str) -> str:
    """One run of the prep coach agent (plan creation, a re-plan, or a chat reply)."""
    from app.services.prep import execute_run  # local import: keeps worker start-up light

    return await execute_run(uuid.UUID(run_id))


async def _startup(_: dict[str, Any]) -> None:
    configure_logging()


class WorkerSettings:
    functions: ClassVar[list[Any]] = [parse_resume, generate_report, run_coach]
    redis_settings = redis_settings()
    on_startup = _startup
    max_tries = JOB_MAX_TRIES
    job_timeout = 300
