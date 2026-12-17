import asyncio
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI
from .database import connect_db, disconnect_db, get_pool
from .routers import auth
from gateway.routers import games
from gateway.routers import narration

import logging

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from gateway.metrics_refresh import refresh_gauges
from gateway.redis_client import connect_redis, disconnect_redis
from prometheus_client import generate_latest, CONTENT_TYPE_LATEST
from gateway.services.a2a_client import AgentError

logging.basicConfig(
    level=logging.INFO,
    format="%(levelname)s:     %(name)s - %(message)s",
)

logger = logging.getLogger("gateway")


@asynccontextmanager
async def lifespan(app: FastAPI):
    await connect_db()       # runs once on startup
    connect_redis()          # lazy: no network I/O, so a down Redis can't block startup
    # Keeps sf2_active_games true without doing DB I/O in the scrape path.
    refresher = asyncio.create_task(refresh_gauges())
    yield
    # Cancel BEFORE closing the pool, or the next tick queries a closed pool.
    refresher.cancel()
    with suppress(asyncio.CancelledError):
        await refresher
    await disconnect_redis() # shutdown in reverse order of startup
    await disconnect_db()

app = FastAPI(title="StoryForge 2.0 API", version="2.0.0", lifespan=lifespan)
app.include_router(auth.router, prefix="/auth", tags=["auth"])


@app.exception_handler(AgentError)
async def agent_error_handler(request: Request, exc: AgentError) -> JSONResponse:
    # Full detail, chained cause included, goes to OUR log...
    logger.error("Agent failure on %s %s: %s", request.method, request.url.path, exc, exc_info=exc)
    # ...and a clean, non-revealing message goes to the client.
    return JSONResponse(
        status_code=502,
        content={"detail": "The story engine is temporarily unavailable. Please try again."},
    )



@app.get("/health")
async def health_check():
    return {"status": "ok", "version": "2.0.0"}


@app.get("/db-test")
async def db_test():
    pool = get_pool()
    async with pool.acquire() as conn:
        result = await conn.fetchval("SELECT COUNT(*) FROM users")
    return {"database": "connected", "user_count": result}

@app.get("/metrics", include_in_schema=False)
def metrics() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


app.include_router(games.router, prefix="/games", tags=["games"])
app.include_router(narration.router, prefix="/narrate", tags=["narration"])