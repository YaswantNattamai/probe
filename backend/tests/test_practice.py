"""Practice: re-answer a weak question from the report and compare before/after (D36)."""

import pytest
from httpx import AsyncClient

from app.providers.base import ProviderError
from app.providers.fake_llm import FakeLLM
from app.schemas.ai import AnswerAssessment
from app.services.practice import compare
from tests.conftest import make_client, register
from tests.helpers import run_jobs
from tests.test_report import COMPLETE, finished_interview
from tests.wsclient import LiveServer


async def _weak_answer(c: AsyncClient, server: LiveServer) -> tuple[str, int]:
    sid, report_id = await finished_interview(c, server)
    await run_jobs()
    rep = (await c.get(f"/sessions/{sid}/report")).json()
    return report_id, rep["say_it_better"][0]["turn_idx"]


async def test_a_stronger_re_answer_is_recognised_and_saved(
    user_client: AsyncClient, live_server: LiveServer
) -> None:
    report_id, turn_idx = await _weak_answer(user_client, live_server)
    r = await user_client.post(
        f"/reports/{report_id}/practice", json={"turn_idx": turn_idx, "answer": COMPLETE}
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["before"]["classification"] == "vague"
    assert body["after"]["classification"] == "complete"
    assert body["verdict"] == "better" and body["newly_covered"]
    assert all(q in COMPLETE for q in body["after"]["evidence"])  # evidence still verified

    weak = "It was a fun project, I liked it a lot."
    again = await user_client.post(
        f"/reports/{report_id}/practice", json={"turn_idx": turn_idx, "answer": weak}
    )
    assert again.json()["verdict"] == "same" and again.json()["still_missing"]

    history = (await user_client.get(f"/reports/{report_id}/practice")).json()
    assert [h["answer"] for h in history] == [COMPLETE, weak]


async def test_only_candidate_answers_of_my_own_report_can_be_practised(
    user_client: AsyncClient, live_server: LiveServer
) -> None:
    report_id, turn_idx = await _weak_answer(user_client, live_server)
    url = f"/reports/{report_id}/practice"
    interviewer_turn = await user_client.post(url, json={"turn_idx": 0, "answer": COMPLETE})
    assert interviewer_turn.status_code == 404
    missing = await user_client.post(url, json={"turn_idx": 999, "answer": COMPLETE})
    assert missing.status_code == 404
    blank = await user_client.post(url, json={"turn_idx": turn_idx, "answer": "   "})
    assert blank.status_code == 422
    async with make_client() as other:
        await register(other, "other@example.com")
        assert (
            await other.post(url, json={"turn_idx": turn_idx, "answer": COMPLETE})
        ).status_code == 404
        assert (await other.get(url)).status_code == 404


async def test_ai_outage_returns_a_clear_retryable_error(
    user_client: AsyncClient, live_server: LiveServer, fake_llm: FakeLLM
) -> None:
    report_id, turn_idx = await _weak_answer(user_client, live_server)
    fake_llm.queue(AnswerAssessment, ProviderError("gemini", "503 overloaded", retryable=True))
    r = await user_client.post(
        f"/reports/{report_id}/practice", json={"turn_idx": turn_idx, "answer": COMPLETE}
    )
    assert r.status_code == 503 and r.json()["error"]["code"] == "ai_unavailable"
    assert (await user_client.get(f"/reports/{report_id}/practice")).json() == []


def _a(classification: str, covered: list[str], missing: list[str]) -> AnswerAssessment:
    return AnswerAssessment(
        classification=classification,  # type: ignore[arg-type]
        covered_probe_targets=covered,
        missing_probe_targets=missing,
        confidence=0.8,
    )


@pytest.mark.parametrize(
    ("before", "after", "verdict"),
    [
        (_a("vague", [], ["a", "b"]), _a("complete", ["a", "b"], []), "better"),
        (_a("partially_correct", ["a"], ["b"]), _a("partially_correct", ["a", "b"], []), "better"),
        (_a("complete", ["a", "b"], []), _a("vague", ["a"], ["b"]), "worse"),
        (_a("vague", ["a"], ["b"]), _a("vague", ["a"], ["b"]), "same"),
        (_a("vague", [], ["a"]), _a("off_topic", [], ["a"]), "worse"),
    ],
)
def test_compare_is_decided_in_code(
    before: AnswerAssessment, after: AnswerAssessment, verdict: str
) -> None:
    got, newly, feedback = compare(before, after)
    assert got == verdict and feedback
    assert newly == [
        t for t in after.covered_probe_targets if t not in before.covered_probe_targets
    ]
