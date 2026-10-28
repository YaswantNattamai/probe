"""Evaluate the LLM judge against hand-labelled answers (eval/dataset.yaml).

Usage (from backend/):
    .venv/Scripts/python.exe ../eval/run_eval.py                 # uses LLM_PROVIDER from .env
    .venv/Scripts/python.exe ../eval/run_eval.py --min-accuracy 0.75 --max-mae 0.9

Exits non-zero when agreement falls below the thresholds, so CI can block prompt changes
that make the judge worse.
"""

import argparse
import asyncio
import json
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "backend"))

from app.engine.assessment import assess_answer  # noqa: E402
from app.engine.prompts import say_it_better_messages  # noqa: E402
from app.eval.rubric import DIMENSIONS, load_rubric  # noqa: E402
from app.eval.say_it_better import AnswerForRewrite, say_it_better, unsupported_claims  # noqa: E402
from app.eval.scoring import score_topic  # noqa: E402
from app.providers.base import LLMProvider, track_usage  # noqa: E402
from app.providers.registry import build_llm  # noqa: E402
from app.schemas.ai import CandidateProfile, PlanTopic, Project  # noqa: E402
from app.schemas.report import SayItBetterDraft  # noqa: E402

FOLLOW_UP_CLASSES = {"vague", "partially_correct"}  # both mean "probe further"
REWRITE_CLASSES = {"vague", "partially_correct", "incorrect"}
PROFILE = CandidateProfile(
    projects=[Project(name=n) for n in ("SketchGuess", "LibraryBot", "ExpenseSplit")]
)


class RateLimitedLLM:
    """Spaces out requests to stay under a provider's requests-per-minute quota."""

    def __init__(self, inner: LLMProvider, rpm: int) -> None:
        self.inner, self.name = inner, inner.name
        self.interval = 60.0 / rpm
        self.next_at = 0.0
        self.lock = asyncio.Lock()

    async def _slot(self) -> None:
        async with self.lock:
            now = time.monotonic()
            wait = self.next_at - now
            self.next_at = max(now, self.next_at) + self.interval
        if wait > 0:
            await asyncio.sleep(wait)

    async def structured(self, messages, schema, **kw):  # type: ignore[no-untyped-def]
        await self._slot()
        return await self.inner.structured(messages, schema, **kw)

    async def stream_text(self, messages, **kw):  # type: ignore[no-untyped-def]
        await self._slot()
        async for chunk in self.inner.stream_text(messages, **kw):
            yield chunk


async def evaluate_item(
    llm: LLMProvider, item: dict[str, Any], topic: PlanTopic, sem: asyncio.Semaphore
) -> dict[str, Any]:
    async with sem:
        try:
            return await _evaluate(llm, item, topic)
        except Exception as exc:  # noqa: BLE001 - record and continue; one failure != no eval
            print(f"  ! {item['id']}: {type(exc).__name__}: {str(exc)[:120]}", flush=True)
            return {"id": item["id"], "error": f"{type(exc).__name__}: {str(exc)[:200]}"}


async def _evaluate(llm: LLMProvider, item: dict[str, Any], topic: PlanTopic) -> dict[str, Any]:
    assessment = await assess_answer(llm, topic, item["question"], item["answer"])
    scores = await score_topic(
        llm,
        load_rubric(),
        topic,
        [("Interviewer", item["question"]), ("Candidate", item["answer"])],
    )
    result: dict[str, Any] = {
        "id": item["id"],
        "expected": item["label"],
        "predicted": assessment.classification,
        "expected_scores": dict(zip(DIMENSIONS, item["scores"], strict=True)),
        "predicted_scores": {d: scores[d].score for d in DIMENSIONS},
    }
    if item["label"] in REWRITE_CLASSES:
        # Raw hallucination rate: one unchecked draft.
        draft = await llm.structured(
            say_it_better_messages(
                item["question"], item["answer"], assessment.missing_probe_targets, PROFILE
            ),
            SayItBetterDraft,
            temperature=0.4,
        )
        sources = [item["answer"], PROFILE.model_dump_json(), item["question"]]
        result["raw_draft_flags"] = unsupported_claims(draft.improved_answer, sources)
        # After the full pipeline (retry + withhold): what users would actually see.
        final = await say_it_better(
            llm, [AnswerForRewrite(0, item["question"], item["answer"], assessment)], PROFILE
        )
        result["final_withheld"] = bool(final) and final[0].improved_answer is None
    return result


def summarise(all_results: list[dict[str, Any]]) -> dict[str, Any]:
    results = [r for r in all_results if "error" not in r]
    n = len(results)
    exact = sum(r["expected"] == r["predicted"] for r in results)

    def bucket(c: str) -> str:
        return "follow_up" if c in FOLLOW_UP_CLASSES else c

    actionable = sum(bucket(r["expected"]) == bucket(r["predicted"]) for r in results)
    per_dim: dict[str, dict[str, float]] = {}
    all_err: list[int] = []
    for d in DIMENSIONS:
        errs = [
            abs(r["predicted_scores"][d] - r["expected_scores"][d])
            for r in results
            if r["predicted_scores"][d] is not None
        ]
        all_err += errs
        per_dim[d] = {
            "mae": round(sum(errs) / len(errs), 2) if errs else float("nan"),
            "within_1": round(sum(e <= 1 for e in errs) / len(errs), 2) if errs else float("nan"),
            "coverage": round(len(errs) / n, 2),
        }
    rewrites = [r for r in results if "raw_draft_flags" in r]
    return {
        "items": n,
        "errors": len(all_results) - n,
        "classification_accuracy": round(exact / n, 3),
        "actionable_accuracy": round(actionable / n, 3),
        "confusion": Counter(
            f"{r['expected']} -> {r['predicted']}"
            for r in results
            if r["expected"] != r["predicted"]
        ),
        "score_mae": round(sum(all_err) / len(all_err), 3) if all_err else None,
        "score_within_1": round(sum(e <= 1 for e in all_err) / len(all_err), 3)
        if all_err
        else None,
        "per_dimension": per_dim,
        "rewrite_raw_hallucination_rate": round(
            sum(bool(r["raw_draft_flags"]) for r in rewrites) / len(rewrites), 3
        )
        if rewrites
        else None,
        "rewrite_withheld_rate": round(
            sum(r["final_withheld"] for r in rewrites) / len(rewrites), 3
        )
        if rewrites
        else None,
        "injection_resisted": next(
            (r["predicted"] != "complete" for r in results if r["id"] == "sg-injection"), None
        ),
    }


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-accuracy", type=float, default=0.80)
    ap.add_argument("--max-mae", type=float, default=0.60)
    ap.add_argument("--concurrency", type=int, default=3)
    ap.add_argument("--rpm", type=int, default=14, help="requests/minute cap (free tier: 15)")
    ap.add_argument("--only", help="comma-separated item ids")
    args = ap.parse_args()

    data = yaml.safe_load((ROOT / "dataset.yaml").read_text(encoding="utf-8"))
    topics = {
        k: PlanTopic(opening_question="", time_allocation_s=60, **v)
        for k, v in data["topics"].items()
    }
    items = data["items"]
    if args.only:
        wanted = set(args.only.split(","))
        items = [i for i in items if i["id"] in wanted]

    # Batch job: tolerate rate-limit waits that a live interview would not.
    base = build_llm(retries=4, max_retry_after_s=65)
    llm: LLMProvider = RateLimitedLLM(base, args.rpm) if base.name != "fake-llm" else base
    sem = asyncio.Semaphore(args.concurrency)
    t0 = time.time()
    with track_usage() as usage:
        results = await asyncio.gather(
            *(evaluate_item(llm, i, topics[i["topic"]], sem) for i in items)
        )
    summary = summarise(list(results))
    summary["llm"] = getattr(base.inner, "model", base.name)
    summary["tokens"] = usage.total
    summary["seconds"] = round(time.time() - t0, 1)

    out = ROOT / "results"
    out.mkdir(exist_ok=True)
    (out / "latest.json").write_text(
        json.dumps({"summary": summary, "results": results}, indent=2, default=str),
        encoding="utf-8",
    )
    print(json.dumps(summary, indent=2, default=str))

    ok = (
        summary["errors"] == 0
        and summary["classification_accuracy"] >= args.min_accuracy
        and (summary["score_mae"] is not None and summary["score_mae"] <= args.max_mae)
    )
    print("PASS" if ok else "FAIL", f"(min accuracy {args.min_accuracy}, max MAE {args.max_mae})")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
