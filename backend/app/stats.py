"""Launch metrics (spec M5): usage, repeat usage, feedback usefulness, score improvement.

    python -m app.stats            # JSON to stdout

Read-only queries over the production database. A script rather than an endpoint, so there
is no admin API surface to secure.
"""

import asyncio
import json
import statistics
from collections import defaultdict
from typing import Any

from sqlalchemy import func, select

from app.db import SessionLocal, engine
from app.models import InterviewSession, Report, User


async def collect() -> dict[str, Any]:
    async with SessionLocal() as db:
        users = await db.scalar(select(func.count()).select_from(User)) or 0
        ended = list(
            await db.execute(
                select(InterviewSession.user_id, InterviewSession.interview_type).where(
                    InterviewSession.status == "ended"
                )
            )
        )
        reports = list(
            await db.execute(
                select(Report.user_id, Report.scores, Report.useful_rating, Report.created_at)
                .where(Report.status == "done")
                .order_by(Report.created_at)
            )
        )
    per_user: dict[Any, int] = defaultdict(int)
    by_type: dict[str, int] = defaultdict(int)
    for user_id, kind in ended:
        per_user[user_id] += 1
        by_type[kind] += 1
    ratings = [r.useful_rating for r in reports if r.useful_rating is not None]
    scores: dict[Any, list[float]] = defaultdict(list)
    for r in reports:
        if r.scores and r.scores.get("overall_score") is not None:
            scores[r.user_id].append(r.scores["overall_score"])
    deltas = [s[-1] - s[0] for s in scores.values() if len(s) >= 2]
    return {
        "users": users,
        "active_users": len(per_user),
        "sessions_completed": len(ended),
        "sessions_by_type": dict(by_type),
        "repeat_users": sum(1 for n in per_user.values() if n >= 2),
        "feedback_ratings": len(ratings),
        "feedback_useful_rate": round(sum(ratings) / len(ratings), 3) if ratings else None,
        "users_with_2plus_reports": len(deltas),
        "mean_score_change_first_to_latest": round(statistics.mean(deltas), 2) if deltas else None,
        "share_of_users_improved": round(sum(d > 0 for d in deltas) / len(deltas), 3)
        if deltas
        else None,
    }


async def main() -> None:
    print(json.dumps(await collect(), indent=2))
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
