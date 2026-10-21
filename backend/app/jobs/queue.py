"""Enqueueing background jobs (ARQ on Redis)."""

from arq import create_pool
from arq.connections import ArqRedis, RedisSettings

from app.config import get_settings

_pool: ArqRedis | None = None


def redis_settings() -> RedisSettings:
    return RedisSettings.from_dsn(get_settings().redis_url)


async def get_queue() -> ArqRedis:
    global _pool
    if _pool is None:
        _pool = await create_pool(redis_settings())
    return _pool


async def enqueue(function: str, *args: str, job_id: str) -> None:
    """`job_id` makes enqueueing idempotent: ARQ ignores a second job with the same id."""
    await (await get_queue()).enqueue_job(function, *args, _job_id=job_id)


async def close_queue() -> None:
    global _pool
    if _pool is not None:
        await _pool.aclose()
        _pool = None
