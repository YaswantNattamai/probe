from httpx import AsyncClient

from app.providers.base import ProviderError
from app.providers.fake_llm import FakeLLM
from app.schemas.ai import CandidateProfile
from app.services.pdf import PdfError, extract_resume_text
from tests.helpers import RESUME_LINES, make_pdf, make_two_column_pdf, run_jobs


async def upload(c: AsyncClient, data: bytes, name: str = "cv.pdf") -> dict:  # type: ignore[type-arg]
    r = await c.post("/resumes", files={"file": (name, data, "application/pdf")})
    return {"http": r.status_code, **r.json()}


async def test_upload_parse_review_edit_flow(user_client: AsyncClient) -> None:
    res = await upload(user_client, make_pdf(RESUME_LINES))
    assert res["http"] == 202 and res["status"] == "pending"
    assert (await user_client.get("/profile")).status_code == 404  # not parsed yet

    await run_jobs()

    assert (await user_client.get(f"/resumes/{res['id']}")).json()["status"] == "done"
    prof = (await user_client.get("/profile")).json()
    assert prof["version"] == 1 and prof["origin"] == "parsed"
    names = [p["name"] for p in prof["profile"]["projects"]]
    assert names == ["SketchGuess", "LibraryBot"]
    assert "500+ students" in " ".join(prof["profile"]["projects"][0]["claimed_impact"])

    edited = prof["profile"]
    edited["projects"][1]["description"] = "Edited by the user"
    r = await user_client.put("/profile", json=edited)
    assert r.status_code == 200 and r.json()["version"] == 2 and r.json()["origin"] == "edited"
    latest = (await user_client.get("/profile")).json()
    assert latest["profile"]["projects"][1]["description"] == "Edited by the user"


async def test_rejects_non_pdf(user_client: AsyncClient) -> None:
    res = await upload(user_client, b"hello, I am not a pdf at all" * 10, "cv.pdf")
    assert res["http"] == 422 and res["error"]["code"] == "invalid_pdf"


async def test_rejects_too_many_pages(user_client: AsyncClient) -> None:
    res = await upload(user_client, make_pdf(RESUME_LINES, pages=5))
    assert res["http"] == 422 and "at most 4 pages" in res["error"]["message"]


async def test_rejects_oversized_file(user_client: AsyncClient) -> None:
    res = await upload(user_client, b"%PDF-" + b"0" * (5 * 1024 * 1024 + 10))
    assert res["http"] == 413


async def test_rejects_pdf_without_text(user_client: AsyncClient) -> None:
    res = await upload(user_client, make_pdf([]))
    assert res["http"] == 422 and "scanned" in res["error"]["message"]


def test_two_column_layout_is_not_interleaved() -> None:
    left = ["SKILLS", "Python", "Go", "Redis", "SQL"]
    right = [
        "PROJECTS",
        "SketchGuess multiplayer game",
        "Built the WebSocket server",
        "LibraryBot",
        "Chatbot for the library",
    ]
    text = extract_resume_text(make_two_column_pdf(left, right, "Asha Rao"), 4).text
    lines = text.splitlines()
    assert lines[0] == "Asha Rao"
    # The whole left column comes before the right column, each in order.
    assert lines[1 : 1 + len(left)] == left
    assert lines[1 + len(left) :] == right


def test_pdf_error_types() -> None:
    import pytest

    with pytest.raises(PdfError):
        extract_resume_text(b"%PDF-garbage", 4)


async def test_parse_failure_is_reported_not_hidden(
    user_client: AsyncClient, fake_llm: FakeLLM
) -> None:
    fake_llm.queue(CandidateProfile, ProviderError("fake", "quota exceeded", retryable=False))
    res = await upload(user_client, make_pdf(RESUME_LINES))
    await run_jobs()
    body = (await user_client.get(f"/resumes/{res['id']}")).json()
    assert body["status"] == "failed" and "try again" in body["error"]
    assert (await user_client.get("/profile")).status_code == 404


async def test_unexpected_job_crash_still_ends_in_failed_state(
    user_client: AsyncClient, fake_llm: FakeLLM
) -> None:
    fake_llm.queue(CandidateProfile, RuntimeError("bug or misconfiguration"))
    res = await upload(user_client, make_pdf(RESUME_LINES))
    await run_jobs()
    assert (await user_client.get(f"/resumes/{res['id']}")).json()["status"] == "failed"


async def test_transient_ai_outage_requeues_the_resume_parse(
    user_client: AsyncClient, fake_llm: FakeLLM
) -> None:
    fake_llm.queue(CandidateProfile, ProviderError("gemini", "503 overloaded", retryable=True))
    res = await upload(user_client, make_pdf(RESUME_LINES))
    await run_jobs()
    assert (await user_client.get(f"/resumes/{res['id']}")).json()["status"] == "done"
