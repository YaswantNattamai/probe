"""Resume upload and profile review/edit."""

import uuid
from datetime import datetime

from fastapi import APIRouter, UploadFile
from pydantic import BaseModel

from app.config import get_settings
from app.deps import DB, CurrentUser
from app.errors import AppError, not_found
from app.jobs.queue import enqueue
from app.models import Resume
from app.schemas.ai import CandidateProfile
from app.services.pdf import PdfError, extract_resume_text
from app.services.profiles import latest_profile, save_profile
from app.services.storage import get_storage

router = APIRouter(tags=["resume & profile"])


class ResumeOut(BaseModel):
    id: uuid.UUID
    original_filename: str
    status: str
    error: str | None
    created_at: datetime


class ProfileOut(BaseModel):
    id: uuid.UUID
    version: int
    origin: str
    profile: CandidateProfile
    updated_at: datetime


def _resume_out(r: Resume) -> ResumeOut:
    return ResumeOut(
        id=r.id,
        original_filename=r.original_filename,
        status=r.status,
        error=r.error,
        created_at=r.created_at,
    )


@router.post("/resumes", status_code=202)
async def upload_resume(file: UploadFile, user: CurrentUser, db: DB) -> ResumeOut:
    s = get_settings()
    data = await file.read(s.max_resume_bytes + 1)
    if len(data) > s.max_resume_bytes:
        raise AppError(
            413, "file_too_large", f"Resume must be at most {s.max_resume_bytes // 2**20} MB"
        )
    try:
        extracted = extract_resume_text(data, s.max_resume_pages)
    except PdfError as exc:
        raise AppError(422, "invalid_pdf", str(exc)) from exc
    key = await get_storage().put(user.id, data, ".pdf")
    resume = Resume(
        user_id=user.id,
        storage_key=key,
        original_filename=(file.filename or "resume.pdf")[:255],
        extracted_text=extracted.text,
        status="pending",
    )
    db.add(resume)
    await db.commit()
    await db.refresh(resume)
    await enqueue("parse_resume", str(resume.id), job_id=f"parse_resume:{resume.id}")
    return _resume_out(resume)


@router.get("/resumes/{resume_id}")
async def get_resume(resume_id: uuid.UUID, user: CurrentUser, db: DB) -> ResumeOut:
    resume = await db.get(Resume, resume_id)
    if resume is None or resume.user_id != user.id:
        raise not_found("Resume")
    return _resume_out(resume)


@router.get("/profile")
async def get_profile(user: CurrentUser, db: DB) -> ProfileOut:
    row = await latest_profile(db, user.id)
    if row is None:
        raise not_found("Profile")
    return ProfileOut(
        id=row.id,
        version=row.version,
        origin=row.origin,
        profile=CandidateProfile.model_validate(row.data),
        updated_at=row.updated_at,
    )


@router.put("/profile")
async def put_profile(body: CandidateProfile, user: CurrentUser, db: DB) -> ProfileOut:
    """Saves the user-reviewed profile as a new version. Interviews use the latest version."""
    previous = await latest_profile(db, user.id)
    row = await save_profile(
        db,
        user.id,
        body,
        origin="edited",
        source_resume_id=previous.source_resume_id if previous else None,
    )
    await db.refresh(row)
    return ProfileOut(
        id=row.id, version=row.version, origin=row.origin, profile=body, updated_at=row.updated_at
    )
