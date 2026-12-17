"""
Short-lived Redis locks to stop paying twice for the same work.
Locks are a COST optimization only: correctness comes from Postgres constraints,
so if Redis is unavailable we fail open and run without the lock.
"""
import logging
import secrets
from contextlib import asynccontextmanager

from redis.exceptions import RedisError

from gateway.metrics import (
    DEPENDENCY_ERRORS,
    DEPENDENCY_POLICIES,
    DEPENDENCY_CALLS,
    REDIS,
    REDIS_FAIL_OPEN,
)
from gateway.redis_client import get_redis

logger = logging.getLogger(__name__)

# Delete the key only if it still holds OUR token, atomically inside Redis.
# A plain DEL could remove someone else's lock if ours expired while we were slow.
_RELEASE_IF_OWNER = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('del', KEYS[1])
end
return 0
"""


class LockBusy(Exception):
    """Another request holds this lock: the same work is already in progress."""


@asynccontextmanager
async def redis_lock(key: str, ttl_seconds: int, operation: str):
    """`operation` is the metric label for this lock's fail-open events: the key
    itself carries a game id and must never become a label."""
    client = get_redis()
    token = secrets.token_hex(16)   # proves ownership at release time
    have_lock = False

    DEPENDENCY_CALLS.labels(REDIS).inc()
    try:
        # NX: set only if absent (exactly one winner). EX: auto-expire if we crash.
        acquired = await client.set(key, token, nx=True, ex=ttl_seconds)
    except RedisError:
        DEPENDENCY_ERRORS.labels(REDIS, DEPENDENCY_POLICIES[REDIS]).inc()
        REDIS_FAIL_OPEN.labels(operation).inc()
        logger.warning("Redis unavailable; running without lock %s (fail open)", key)
    else:
        # Losing the race is a normal outcome, not a dependency failure, so it is
        # raised OUTSIDE the error counting above.
        if not acquired:
            raise LockBusy(key)
        have_lock = True

    try:
        yield
    finally:
        if have_lock:
            DEPENDENCY_CALLS.labels(REDIS).inc()
            try:
                await client.eval(_RELEASE_IF_OWNER, 1, key, token)
            except RedisError:
                DEPENDENCY_ERRORS.labels(REDIS, DEPENDENCY_POLICIES[REDIS]).inc()
                REDIS_FAIL_OPEN.labels(f"{operation}_release").inc()
                logger.warning("Could not release lock %s; it expires in %ss", key, ttl_seconds)