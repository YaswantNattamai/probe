"""Milestone 2: delivery metrics, rubric, scoring validation, say-it-better, report API."""

import uuid
from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select

from app.config import get_settings
from app.db import SessionLocal
from app.eval.delivery import TurnText, compute_delivery, count_fillers
from app.eval.rubric import Rubric, load_rubric
from app.eval.say_it_better import AnswerForRewrite, pick_weakest, say_it_better, unsupported_claims
from app.eval.scoring import score_topic
from app.models import AuditLog, InterviewSession, User
from app.providers.base import ProviderError
from app.providers.fake_llm import FakeLLM
from app.schemas.ai import AnswerAssessment, CandidateProfile, PlanTopic, Project
from app.schemas.report import DimensionJudgement, SayItBetterDraft, TopicJudgement
from tests.conftest import make_client, new_session, ready_profile, register
from tests.helpers import run_jobs
from tests.wsclient import LiveServer, open_ws

TOPIC = PlanTopic(
    title="Project: SketchGuess",
    kind="project",
    resume_ref="SketchGuess",
    opening_question="Tell me about SketchGuess.",
    probe_targets=["problem solved", "key design choice and why", "measurable result"],
    time_allocation_s=180,
)
VAGUE = "It was a nice project and I worked on it."
COMPLETE = (
    "The problem was that students needed a fun way to practise drawing together, and nothing "
    "existed. I chose WebSockets instead of polling because latency mattered for the game. "
    "In the end it reduced round start time to two seconds."
)

# --- delivery metrics ------------------------------------------------------------------------


def test_filler_counting_handles_phrases_and_like_heuristic() -> None:
    f = count_fillers(
        "Um, so basically, you know, it was like really fast. I would like more. Umm."
    )
    assert f["um"] == 2 and f["basically"] == 1 and f["you know"] == 1 and f["like"] == 1


def test_like_as_a_verb_or_comparison_is_not_a_filler() -> None:
    assert count_fillers("It looks like a graph. I like Go. Something like that.")["like"] == 0


def test_delivery_metrics_text_mode() -> None:
    long_answer = " ".join(["word"] * 300)
    m = compute_delivery(
        [
            TurnText(0, "interviewer", "Tell me about the project please"),
            TurnText(1, "candidate", "Um it was um a chat app"),
            TurnText(2, "interviewer", "Why?"),
            TurnText(3, "candidate", long_answer),
        ]
    )
    assert m.answer_count == 2 and m.longest_answer_turn == 3 and m.answers[1].rambling
    assert m.answers[0].fillers == 2 and m.top_fillers[0] == ("um", 2)
    assert m.avg_wpm is None and m.long_pauses is None  # no speech timing in text mode
    assert 0.95 < m.talk_ratio < 1.0


def test_delivery_metrics_voice_timing() -> None:
    m = compute_delivery(
        [TurnText(1, "candidate", " ".join(["w"] * 150), speech_s=60, long_pauses=2)]
    )
    assert m.avg_wpm == 150.0 and m.long_pauses == 2


# --- rubric ------------------------------------------------------------------------------------


def test_rubric_has_five_dimensions_with_five_anchors() -> None:
    r = load_rubric()
    assert list(r.dimensions) == ["clarity", "depth", "ownership", "impact", "structure"]
    assert "IMPACT" in r.as_prompt() and "5:" in r.as_prompt()


def test_rubric_validation_rejects_missing_anchor(tmp_path: Path) -> None:
    bad = load_rubric().model_dump()
    del bad["dimensions"]["depth"]["anchors"][3]
    with pytest.raises(ValueError):
        Rubric.model_validate(bad)


# --- scoring evidence --------------------------------------------------------------------------


def judgement(quote: str, score: int = 3) -> TopicJudgement:
    d = DimensionJudgement(score=score, evidence_quotes=[quote], justification="x")
    return TopicJudgement(clarity=d, depth=d, ownership=d, impact=d, structure=d)


async def test_scoring_retries_on_fabricated_quote_then_accepts() -> None:
    llm = FakeLLM()
    llm.queue(
        TopicJudgement, judgement("I scaled it to a million users"), judgement("I chose WebSockets")
    )
    s = await score_topic(
        llm, load_rubric(), TOPIC, [("Interviewer", "q"), ("Candidate", COMPLETE)]
    )
    assert s["depth"].score == 3 and s["depth"].evidence == ["I chose WebSockets"]


async def test_scoring_without_real_evidence_gives_no_score() -> None:
    llm = FakeLLM()
    llm.queue(TopicJudgement, judgement("fabricated", 5), judgement("still fabricated", 5))
    s = await score_topic(llm, load_rubric(), TOPIC, [("Candidate", COMPLETE)])
    assert all(v.score is None and v.evidence == [] for v in s.values())


async def test_interviewer_words_are_not_valid_evidence() -> None:
    llm = FakeLLM()
    llm.queue(TopicJudgement, judgement("Tell me about"), judgement("Tell me about"))
    s = await score_topic(
        llm, load_rubric(), TOPIC, [("Interviewer", "Tell me about it"), ("Candidate", VAGUE)]
    )
    assert s["clarity"].score is None


# --- say it better -----------------------------------------------------------------------------

PROFILE = CandidateProfile(
    projects=[
        Project(
            name="SketchGuess",
            tech_stack=["React", "FastAPI"],
            claimed_impact=["used by 500+ students"],
        )
    ]
)


def test_claim_checker_flags_invented_numbers_and_tech() -> None:
    src = [COMPLETE, PROFILE.model_dump_json()]
    flags = unsupported_claims(
        "The problem was real. We used Kafka and served 10000 users with FastAPI for 500 students.",
        src,
    )
    assert flags == ["10000", "Kafka"]


def test_claim_checker_ignores_placeholders_and_sentence_starts() -> None:
    text = "Students needed it. As a result, [number of users] played. I chose WebSockets."
    assert unsupported_claims(text, [COMPLETE]) == []


def a(cls: str, missing: int, idx: int) -> AnswerForRewrite:
    return AnswerForRewrite(
        idx,
        "q",
        "answer text",
        AnswerAssessment(classification=cls, missing_probe_targets=["t"] * missing, confidence=0.8),
    )  # type: ignore[arg-type]


def test_pick_weakest_orders_by_severity_and_skips_non_answers() -> None:
    picked = pick_weakest(
        [
            a("complete", 0, 1),
            a("vague", 1, 2),
            a("non_answer", 3, 3),
            a("incorrect", 0, 4),
            a("vague", 3, 5),
            a("partially_correct", 2, 6),
        ]
    )
    assert [p.turn_idx for p in picked] == [4, 5, 2]


async def test_rewrite_withheld_when_it_keeps_inventing_facts() -> None:
    llm = FakeLLM()
    bad = SayItBetterDraft(
        missing=["metrics"], improved_answer="It served 1000000 users on Kubernetes."
    )
    llm.queue(SayItBetterDraft, bad, bad)
    items = await say_it_better(llm, [a("vague", 2, 1)], PROFILE)
    assert items[0].improved_answer is None and "Kubernetes" in items[0].unsupported_claims


# --- end-to-end report flow --------------------------------------------------------------------


async def finished_interview(c: AsyncClient, server: LiveServer) -> tuple[str, str]:
    await ready_profile(c)
    sid = str((await new_session(c))["id"])
    ws = await open_ws(server, c, sid)
    await ws.send({"type": "session.start", "protocol_version": 1})
    await ws.until("interviewer.speaking.end")
    await ws.answer(VAGUE)
    await ws.answer(COMPLETE)
    await ws.send({"type": "session.end"})
    ended = (await ws.until("session.ended"))[-1]
    return sid, str(ended["report_id"])


async def test_report_generated_with_evidence_metrics_and_rewrites(
    user_client: AsyncClient, live_server: LiveServer
) -> None:
    sid, report_id = await finished_interview(user_client, live_server)
    pending = (await user_client.get(f"/sessions/{sid}/report")).json()
    assert pending["id"] == report_id and pending["status"] == "pending"

    await run_jobs()
    rep = (await user_client.get(f"/sessions/{sid}/report")).json()
    assert rep["status"] == "done"
    answers = VAGUE + " " + COMPLETE
    for topic in rep["scores"]["topics"]:
        for dim in topic["scores"].values():
            assert dim["score"] is None or all(q in answers for q in dim["evidence"])
    assert rep["scores"]["overall_score"] is not None
    assert rep["metrics"]["answer_count"] == 2 and rep["metrics"]["avg_wpm"] is None
    assert rep["say_it_better"] and rep["say_it_better"][0]["original"] == VAGUE
    assert all(i["unsupported_claims"] == [] for i in rep["say_it_better"])

    hist = (await user_client.get("/history")).json()
    assert len(hist["points"]) == 1 and hist["weakest"]["advice"]
    assert hist["most_missed_target"] is not None


async def test_failed_report_is_reported_and_retryable(
    user_client: AsyncClient, live_server: LiveServer, fake_llm: FakeLLM
) -> None:
    sid, report_id = await finished_interview(user_client, live_server)
    fake_llm.queue(TopicJudgement, RuntimeError("judge exploded"))
    await run_jobs()
    rep = (await user_client.get(f"/sessions/{sid}/report")).json()
    assert rep["status"] == "failed" and "try again" in rep["error"]
    assert (await user_client.post(f"/reports/{report_id}/retry")).status_code == 202
    await run_jobs()
    assert (await user_client.get(f"/sessions/{sid}/report")).json()["status"] == "done"


async def test_share_link_is_opt_in_revocable_and_audited(
    user_client: AsyncClient, live_server: LiveServer
) -> None:
    _, report_id = await finished_interview(user_client, live_server)
    await run_jobs()
    token = (await user_client.post(f"/reports/{report_id}/share")).json()["token"]
    async with make_client() as anonymous:
        shared = await anonymous.get(f"/shared/{token}")
        assert shared.status_code == 200 and shared.json()["session_id"] == ""
        await user_client.delete(f"/reports/{report_id}/share")
        assert (await anonymous.get(f"/shared/{token}")).status_code == 404
    async with SessionLocal() as db:
        actions = list(await db.scalars(select(AuditLog.action).order_by(AuditLog.created_at)))
    assert actions == ["report.share", "report.unshare"]


async def test_other_users_cannot_touch_my_report(
    user_client: AsyncClient, live_server: LiveServer
) -> None:
    sid, report_id = await finished_interview(user_client, live_server)
    await run_jobs()
    async with make_client() as bob:
        await register(bob, "bob@example.com")
        assert (await bob.get(f"/sessions/{sid}/report")).status_code == 404
        assert (await bob.post(f"/reports/{report_id}/share")).status_code == 404
        assert (await bob.delete(f"/reports/{report_id}/share")).status_code == 404
        assert (await bob.post(f"/reports/{report_id}/retry")).status_code == 404
        assert (await bob.get("/history")).json()["points"] == []


async def test_delete_account_removes_everything(
    user_client: AsyncClient, live_server: LiveServer
) -> None:
    await finished_interview(user_client, live_server)
    me = (await user_client.get("/auth/me")).json()
    user_dir = get_settings().storage_dir / me["id"]
    assert user_dir.exists()

    assert (await user_client.delete("/me")).status_code == 204
    async with SessionLocal() as db:
        assert await db.get(User, uuid.UUID(me["id"])) is None
        assert await db.scalar(select(func.count()).select_from(InterviewSession)) == 0
        assert await db.scalar(select(AuditLog.action)) == "account.delete"
    assert not user_dir.exists()
    login = await user_client.post(
        "/auth/login", json={"email": "a@example.com", "password": "correct-horse-1"}
    )
    assert login.status_code == 401


async def test_transient_ai_outage_requeues_the_report_instead_of_failing(
    user_client: AsyncClient, live_server: LiveServer, fake_llm: FakeLLM
) -> None:
    """Gemini's free tier returns 503 'overloaded' for minutes at a time; a few seconds of
    in-call retries are not enough, so the job re-queues itself (D34)."""
    sid, _ = await finished_interview(user_client, live_server)
    fake_llm.queue(TopicJudgement, ProviderError("gemini", "503 overloaded", retryable=True))
    await run_jobs()
    assert (await user_client.get(f"/sessions/{sid}/report")).json()["status"] == "done"


async def test_persistent_ai_outage_still_ends_in_failed_state(
    user_client: AsyncClient, live_server: LiveServer, fake_llm: FakeLLM
) -> None:
    sid, _ = await finished_interview(user_client, live_server)
    for _ in range(10):
        fake_llm.queue(TopicJudgement, ProviderError("gemini", "503 overloaded", retryable=True))
    await run_jobs()
    rep = (await user_client.get(f"/sessions/{sid}/report")).json()
    assert rep["status"] == "failed" and "try again" in rep["error"]


async def test_interview_list_shows_report_progress(
    user_client: AsyncClient, live_server: LiveServer
) -> None:
    sid, report_id = await finished_interview(user_client, live_server)
    item = (await user_client.get("/sessions")).json()["items"][0]
    assert item["id"] == sid and item["report_id"] == report_id
    assert item["report_status"] == "pending"
    await run_jobs()
    item = (await user_client.get("/sessions")).json()["items"][0]
    assert item["report_status"] == "done"
