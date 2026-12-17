"""Background refresh for gauges whose truth lives in Postgres.

/metrics is a sync route served from FastAPI's threadpool, so a scrape-time
collector would have to reach the asyncpg pool across the event loop and would
couple Prometheus' scrape timeout to database latency: one slow query would
stop EVERY gateway metric from being scraped, not just this one. Refreshing in
the background keeps the scrape path pure CPU, at the cost of the value being
up to REFRESH_SECONDS old -- immaterial for "active right now".
"""
import asyncio
import logging

from gateway.database import get_pool
from gateway.metrics import ACTIVE_GAMES

logger = logging.getLogger(__name__)

# Under the 15s scrape interval, so each scrape sees a value refreshed since the
# last one. Cost is one cheap COUNT per tick.
REFRESH_SECONDS = 10


async def _refresh_active_games() -> None:
    pool = get_pool()
    async with pool.acquire() as conn:
        count = await conn.fetchval("SELECT count(*) FROM games WHERE status = 'active'")
    ACTIVE_GAMES.set(count)


async def refresh_gauges() -> None:
    """Runs until cancelled. A failed refresh leaves the last known value, which
    is less wrong than 0, and the next tick retries.

    asyncio.CancelledError is a BaseException, so `except Exception` does not
    swallow it and shutdown still cancels this cleanly.
    """
    while True:
        try:
            await _refresh_active_games()
        except Exception:
            logger.exception("active-games gauge refresh failed; keeping last value")
        await asyncio.sleep(REFRESH_SECONDS)
