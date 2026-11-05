"""Per-turn latency: from the end of the candidate's speech to the first interviewer audio.

Timestamps are time.perf_counter() values (monotonic), set by whichever stage reaches them.
Text mode has no speech/endpoint/STT stages; its clock starts when the answer arrives.
"""

import uuid
from dataclasses import dataclass

from prometheus_client import Histogram
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import TurnLatency

# Fine low buckets: most server-side stages take 1-50 ms, and histogram_quantile can only
# interpolate within a bucket (with 50 ms as the first bound every fast p95 read as 47.5 ms).
_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.2, 0.3, 0.5, 0.75, 1.0, 1.5, 2.0, 3.0, 4.0, 6.0, 10.0)
TURN_STAGE = Histogram(
    "probe_turn_stage_seconds", "Per-stage turn latency", ["stage"], buckets=_BUCKETS
)
TURN_TOTAL = Histogram(
    "probe_turn_latency_seconds",
    "End of answer to first interviewer output",
    ["mode"],
    buckets=_BUCKETS,
)


@dataclass
class TurnTiming:
    mode: str  # "voice" | "text"
    speech_end: float | None = None  # voice: last speech frame (start of trailing silence)
    endpoint: float | None = None  # voice: end of turn detected
    final: float | None = None  # voice: final transcript ready; text: answer received
    decided: float | None = None  # assessment + policy done
    first_sentence: float | None = None  # first phrased sentence released
    first_audio: float | None = None  # voice: first TTS chunk sent; text: first caption sent

    def stages_ms(self) -> dict[str, float | None]:
        def ms(a: float | None, b: float | None) -> float | None:
            return round((b - a) * 1000, 1) if a is not None and b is not None else None

        start = self.speech_end if self.speech_end is not None else self.final
        return {
            "endpoint_ms": ms(self.speech_end, self.endpoint),
            "stt_final_ms": ms(self.endpoint, self.final),
            "engine_ms": ms(self.final, self.decided),
            "llm_ttft_ms": ms(self.decided, self.first_sentence),
            "tts_first_audio_ms": ms(self.first_sentence, self.first_audio),
            "total_ms": ms(start, self.first_audio),
        }


async def record_latency(
    sessions: async_sessionmaker[AsyncSession], turn_id: uuid.UUID, timing: TurnTiming
) -> dict[str, float | None]:
    stages = timing.stages_ms()
    for stage, value in stages.items():
        if value is not None and stage != "total_ms":
            TURN_STAGE.labels(stage.removesuffix("_ms")).observe(value / 1000)
    if stages["total_ms"] is not None:
        TURN_TOTAL.labels(timing.mode).observe(stages["total_ms"] / 1000)
    async with sessions() as db:
        db.add(TurnLatency(turn_id=turn_id, **stages))
        await db.commit()
    return stages
