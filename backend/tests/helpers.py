"""Test helpers: synthetic resume PDFs and running queued ARQ jobs."""

import pymupdf
from arq.worker import Worker

from app.jobs.queue import get_queue
from app.jobs.worker import JOB_MAX_TRIES, WorkerSettings

RESUME_LINES = [
    "Asha Rao",
    "PROJECTS",
    "SketchGuess | React, FastAPI, WebSockets",
    "- Real-time multiplayer drawing game used by 500+ students",
    "- Cut round latency by 40% with Redis pub/sub",
    "LibraryBot | Python, LangChain",
    "- Chatbot answering questions about the college library",
    "EXPERIENCE",
    "Acme Labs | Backend Intern",
    "- Built a billing reconciliation service in Go",
    "SKILLS",
    "Python, Go, PostgreSQL, Redis, React",
]


def make_pdf(lines: list[str], pages: int = 1) -> bytes:
    doc = pymupdf.open()
    for _ in range(pages):
        page = doc.new_page()
        y = 72.0
        for line in lines:
            page.insert_text((72, y), line, fontsize=11)
            y += 16
    data: bytes = doc.tobytes()
    doc.close()
    return data


def make_two_column_pdf(left: list[str], right: list[str], header: str) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()  # 595 x 842 pt (A4)
    page.insert_text((72, 60), header, fontsize=16)
    for i, line in enumerate(left):
        page.insert_text((40, 120 + i * 16), line, fontsize=10)
    for i, line in enumerate(right):
        page.insert_text((330, 120 + i * 16), line, fontsize=10)
    data: bytes = doc.tobytes()
    doc.close()
    return data


async def run_jobs() -> None:
    """Process every queued job with a real ARQ worker, then return (burst mode)."""
    worker = Worker(
        functions=WorkerSettings.functions,
        redis_pool=await get_queue(),
        burst=True,
        max_tries=JOB_MAX_TRIES,
        poll_delay=0.01,
        handle_signals=False,
    )
    await worker.main()
