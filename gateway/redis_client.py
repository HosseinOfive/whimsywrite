"""One Redis client per process, created at startup (same pattern as the DB pool)."""
import redis.asyncio as redis

from gateway.config import settings

_client: redis.Redis | None = None


def connect_redis() -> None:
    global _client
    # from_url is lazy: no network I/O here, so a down Redis can't block startup.
    # Short timeouts: a lock is a ~1ms operation. If Redis can't answer in 1s,
    # treat it as down and fail open, rather than stall every turn.
    _client = redis.from_url(
        settings.REDIS_URL,
        decode_responses=True,
        socket_connect_timeout=1,
        socket_timeout=1,
    )


async def disconnect_redis() -> None:
    if _client is not None:
        await _client.aclose()


def get_redis() -> redis.Redis:
    if _client is None:
        raise RuntimeError("Redis client not initialized (lifespan not run?)")
    return _client