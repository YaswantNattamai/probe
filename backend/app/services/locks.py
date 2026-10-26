"""Distributed per-session lock on Redis (SET NX PX + compare-and-delete release).

Guarantees at most one interviewer action is being produced for a session at a time, even
if two connections or two server instances try to drive the same session.
"""

import asyncio
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from app.redis_client import redis

# Delete the key only if we still own it (another holder may have taken it after expiry).
_RELEASE = """
if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) end
return 0
"""


class LockTimeout(Exception):
    pass


@asynccontextmanager
async def redis_lock(name: str, ttl_ms: int = 60_000, wait_s: float = 30.0) -> AsyncIterator[None]:
    key = f"probe:lock:{name}"
    token = uuid.uuid4().hex
    deadline = asyncio.get_running_loop().time() + wait_s
    while not await redis.set(key, token, nx=True, px=ttl_ms):
        if asyncio.get_running_loop().time() > deadline:
            raise LockTimeout(name)
        await asyncio.sleep(0.05)
    try:
        yield
    finally:
        # Shielded so a cancellation arriving now can't leave the lock held until TTL expiry.
        await asyncio.shield(redis.eval(_RELEASE, 1, key, token))  # type: ignore[arg-type]
