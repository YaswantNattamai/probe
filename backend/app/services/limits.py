"""Abuse and cost control, enforced server-side in Redis (spec 12).

- Rate limits: fixed-window counters (INCR + EXPIRE). Simple and cheap. A burst can reach
  2x the limit across a window boundary, which is acceptable for abuse protection.
- Daily interview minutes: a session RESERVES its full duration when created (atomic Lua
  check-and-increment, so parallel requests can't overshoot) and unused minutes are
  refunded when it ends.
- Daily LLM tokens: counted as they are used; checked before session creation and before
  each answer. Mid-interview, hitting the cap wraps the interview up instead of failing.
Counters are per user per UTC day and expire after two days.
"""

from datetime import UTC, datetime

from app.config import get_settings
from app.errors import AppError
from app.redis_client import redis

_DAY_TTL_S = 2 * 24 * 3600

# Atomically: if current + amount > cap then reject, else add. Returns the new value or -1.
_RESERVE = """
local current = tonumber(redis.call('get', KEYS[1]) or '0')
if current + tonumber(ARGV[1]) > tonumber(ARGV[2]) then return -1 end
local value = redis.call('incrby', KEYS[1], ARGV[1])
redis.call('expire', KEYS[1], ARGV[3])
return value
"""


def _day() -> str:
    return datetime.now(UTC).strftime("%Y%m%d")


def _key(user_id: object, what: str) -> str:
    return f"probe:usage:{user_id}:{_day()}:{what}"


async def check_rate(name: str, user_id: object, limit: int, window_s: int) -> None:
    key = f"probe:rate:{name}:{user_id}:{int(datetime.now(UTC).timestamp()) // window_s}"
    pipe = redis.pipeline()
    pipe.incr(key)
    pipe.expire(key, window_s)
    count, _ = await pipe.execute()
    if int(count) > limit:
        raise AppError(
            429,
            "rate_limited",
            "Too many requests. Please wait a little and try again.",
            {"limit": limit, "window_s": window_s},
        )


async def reserve_minutes(user_id: object, minutes: int) -> None:
    cap = get_settings().daily_interview_minutes
    key = _key(user_id, "minutes")
    result = await redis.eval(_RESERVE, 1, key, str(minutes), str(cap), str(_DAY_TTL_S))  # type: ignore[misc]
    if int(result) < 0:
        used = int(await redis.get(key) or 0)
        raise AppError(
            429,
            "daily_minutes_exceeded",
            f"Daily practice limit reached ({cap} min). {max(0, cap - used)} min left today.",
            {"cap": cap, "used": used},
        )


async def refund_minutes(user_id: object, minutes: float) -> None:
    if minutes >= 1:
        await redis.decrby(_key(user_id, "minutes"), int(minutes))


async def add_tokens(user_id: object, tokens: int) -> None:
    if tokens:
        key = _key(user_id, "tokens")
        pipe = redis.pipeline()
        pipe.incrby(key, tokens)
        pipe.expire(key, _DAY_TTL_S)
        await pipe.execute()


async def tokens_left_today(user_id: object) -> int:
    used = int(await redis.get(_key(user_id, "tokens")) or 0)
    return get_settings().daily_llm_tokens - used


async def require_tokens(user_id: object) -> None:
    if await tokens_left_today(user_id) <= 0:
        raise AppError(
            429,
            "daily_tokens_exceeded",
            "You've reached today's AI usage limit. It resets at midnight UTC.",
        )


def cost_usd(input_tokens: int, output_tokens: int) -> float:
    s = get_settings()
    return round(
        (input_tokens * s.llm_price_input_per_m + output_tokens * s.llm_price_output_per_m) / 1e6, 6
    )
