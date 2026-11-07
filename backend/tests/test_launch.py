"""M5: report usefulness rating and launch metrics."""

from httpx import AsyncClient

from app.stats import collect
from tests.conftest import make_client, register
from tests.helpers import run_jobs
from tests.test_report import finished_interview
from tests.wsclient import LiveServer


async def test_rating_is_owner_only_and_can_be_changed(
    user_client: AsyncClient, live_server: LiveServer
) -> None:
    sid, report_id = await finished_interview(user_client, live_server)
    early = await user_client.post(f"/reports/{report_id}/rating", json={"useful": True})
    assert early.status_code == 409  # not generated yet
    await run_jobs()
    r = await user_client.post(
        f"/reports/{report_id}/rating", json={"useful": False, "comment": "too harsh"}
    )
    assert r.status_code == 200 and r.json()["useful"] is False
    r = await user_client.post(f"/reports/{report_id}/rating", json={"useful": True})
    assert r.json()["useful"] is True
    assert (await user_client.get(f"/sessions/{sid}/report")).json()["useful"] is True
    async with make_client() as bob:
        await register(bob, "bob@example.com")
        assert (
            await bob.post(f"/reports/{report_id}/rating", json={"useful": False})
        ).status_code == 404


async def test_launch_metrics(user_client: AsyncClient, live_server: LiveServer) -> None:
    _, first = await finished_interview(user_client, live_server)
    _, second = await finished_interview(user_client, live_server)
    await run_jobs()
    await user_client.post(f"/reports/{first}/rating", json={"useful": True})
    await user_client.post(f"/reports/{second}/rating", json={"useful": False})
    async with make_client() as idle:
        await register(idle, "idle@example.com")

    stats = await collect()
    assert stats["users"] == 2 and stats["active_users"] == 1
    assert stats["sessions_completed"] == 2 and stats["repeat_users"] == 1
    assert stats["feedback_ratings"] == 2 and stats["feedback_useful_rate"] == 0.5
    assert stats["users_with_2plus_reports"] == 1
    assert stats["mean_score_change_first_to_latest"] is not None
