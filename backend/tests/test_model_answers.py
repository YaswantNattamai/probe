"""Model answers in the report: each CS question asked gets a key-point checklist and an answer."""

from httpx import AsyncClient

from app.engine.cs_bank import load_bank
from app.eval.model_answers import MAX_CHARS, ConceptQuestion, clean, model_answers
from app.providers.base import ProviderError
from app.providers.fake_llm import FakeLLM
from app.schemas.report import ModelAnswerDraft, ModelAnswersDraft
from tests.conftest import new_session, ready_profile
from tests.helpers import run_jobs
from tests.test_report import finished_interview
from tests.wsclient import LiveServer, open_ws

Q1 = ConceptQuestion(
    0, "OS: deadlock", "What is a deadlock?", ["four conditions", "prevention"], {"prevention"}
)
Q2 = ConceptQuestion(
    1, "DBMS: keys", "What is a foreign key?", ["references another table", "integrity"]
)


def test_clean_removes_markdown_and_caps_length_at_a_sentence() -> None:
    assert (
        clean("**Deadlock** is:\n- circular wait\n- `hold` and wait")
        == "Deadlock is: circular wait hold and wait"
    )
    long = "A deadlock is a cycle of waiting. " * 60
    out = clean(long)
    assert len(out) <= MAX_CHARS and out.endswith(".")


async def test_one_call_answers_all_questions_and_marks_covered_points() -> None:
    llm = FakeLLM()
    out = await model_answers(llm, [Q1, Q2])
    assert [c[0] for c in llm.calls] == ["ModelAnswersDraft"]  # batched: one call for both
    assert [a.topic_index for a in out] == [0, 1] and all(a.model_answer for a in out)
    assert [(k.point, k.covered) for k in out[0].key_points] == [
        ("four conditions", False),
        ("prevention", True),
    ]
    assert not any(k.covered for k in out[1].key_points)


async def test_answers_for_questions_not_asked_are_ignored_and_skipped_ones_retried() -> None:
    llm = FakeLLM()
    first = ModelAnswersDraft(
        answers=[
            ModelAnswerDraft(topic_index=0, model_answer="A deadlock is a cycle of waiting."),
            ModelAnswerDraft(topic_index=7, model_answer="Not a question we asked."),
        ]
    )
    retry = ModelAnswersDraft(
        answers=[ModelAnswerDraft(topic_index=1, model_answer="A foreign key references a row.")]
    )
    llm.queue(ModelAnswersDraft, first, retry)
    out = await model_answers(llm, [Q1, Q2])
    assert [a.model_answer for a in out] == [
        "A deadlock is a cycle of waiting.",
        "A foreign key references a row.",
    ]
    assert len(llm.calls) == 2


async def test_a_question_still_missing_after_the_retry_keeps_its_checklist() -> None:
    llm = FakeLLM()
    empty = ModelAnswersDraft(answers=[])
    llm.queue(ModelAnswersDraft, empty, empty)
    out = await model_answers(llm, [Q1])
    assert out[0].model_answer is None and len(out[0].key_points) == 2


async def test_no_concept_questions_means_no_llm_call() -> None:
    llm = FakeLLM()
    assert await model_answers(llm, []) == [] and llm.calls == []


# --- end to end --------------------------------------------------------------------------------

BANK = {t.title: t for s in load_bank().subjects.values() for t in s.topics}


async def _cs_interview(c: AsyncClient, server: LiveServer, answers: list[str]) -> str:
    await ready_profile(c)
    s = await new_session(
        c, interview_type="cs_fundamentals", topics=["OS: deadlock", "DBMS: normalization"]
    )
    sid = str(s["id"])
    ws = await open_ws(server, c, sid)
    await ws.send({"type": "session.start", "protocol_version": 1})
    await ws.until("interviewer.speaking.end")
    for a in answers:
        await ws.answer(a)
    await ws.send({"type": "session.end"})
    await ws.until("session.ended")
    return sid


async def test_cs_report_has_a_model_answer_for_every_question_even_i_dont_know(
    user_client: AsyncClient, live_server: LiveServer
) -> None:
    sid = await _cs_interview(user_client, live_server, ["I don't know."])
    await run_jobs()
    rep = (await user_client.get(f"/sessions/{sid}/report")).json()
    assert rep["status"] == "done"
    items = rep["model_answers"]
    assert items and items[0]["title"] == "OS: deadlock"
    bank = BANK["OS: deadlock"]
    assert items[0]["question"] == bank.question
    assert [k["point"] for k in items[0]["key_points"]] == bank.targets  # curated, not generated
    assert not any(k["covered"] for k in items[0]["key_points"])  # "I don't know" covers nothing
    assert items[0]["model_answer"]
    assert rep["say_it_better"] == []  # nothing of theirs to rewrite


async def test_project_interviews_have_no_model_answers(
    user_client: AsyncClient, live_server: LiveServer
) -> None:
    sid, _ = await finished_interview(user_client, live_server)
    await run_jobs()
    assert (await user_client.get(f"/sessions/{sid}/report")).json()["model_answers"] == []


async def test_model_answer_outage_does_not_fail_the_report(
    user_client: AsyncClient, live_server: LiveServer, fake_llm: FakeLLM
) -> None:
    sid = await _cs_interview(user_client, live_server, ["I don't know."])
    fake_llm.queue(ModelAnswersDraft, ProviderError("gemini", "busy", retryable=True))
    await run_jobs()
    rep = (await user_client.get(f"/sessions/{sid}/report")).json()
    assert rep["status"] == "done" and rep["scores"] is not None
    assert rep["model_answers"][0]["model_answer"] is None
    assert rep["model_answers"][0]["key_points"]
