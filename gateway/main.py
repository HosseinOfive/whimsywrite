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
from prometheus_fastapi_instrumentator import Instrumentator
from gateway.services.a2a_client import AgentError, AGENT_ERROR_DETAIL
from gateway.routers import genres
from gateway.routers import admin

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
    await admin.close_grafana_client()  # the proxy's pooled sockets
    await disconnect_redis() # shutdown in reverse order of startup
    await disconnect_db()

app = FastAPI(title="WhimsyWrite 2.0 API", version="2.0.0", lifespan=lifespan)
app.include_router(auth.router, prefix="/auth", tags=["auth"])
app.include_router(genres.router, prefix="/genres", tags=["genres"])
app.include_router(admin.router, prefix="/admin", tags=["admin"])

@app.exception_handler(AgentError)
async def agent_error_handler(request: Request, exc: AgentError) -> JSONResponse:
    # Full detail, chained cause included, goes to OUR log...
    logger.error("Agent failure on %s %s: %s", request.method, request.url.path, exc, exc_info=exc)
    # ...and a clean, non-revealing message goes to the client.
    return JSONResponse(
        status_code=502,
        content={"detail": AGENT_ERROR_DETAIL},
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
    # A route, not a make_asgi_app() mount: a mount answers /metrics with a 307
    # redirect to /metrics/, which Prometheus does not follow.
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


app.include_router(games.router, prefix="/games", tags=["games"])
app.include_router(narration.router, prefix="/narrate", tags=["narration"])

# instrument() only, never expose(): the instrumentator registers into the same
# default prometheus_client REGISTRY that our /metrics route already reads, so
# the HTTP series show up there for free. Calling expose() would register a
# SECOND route on /metrics -- FastAPI allows duplicate paths and silently serves
# whichever was registered first, which is a miserable thing to debug.
#
# /metrics is excluded so scrapes do not inflate the request counts they report.
# ^/admin/grafana is excluded for the same reason one level up: the proxied
# dashboard is dozens of asset and /api/ds/query requests per page, repeating on
# its 10s refresh, and counting them would mean watching the dashboard changed
# the dashboard. Observing a system should not be most of its measured traffic.
# excluded_handlers are regexes matched with .search() against the TEMPLATED
# handler ("/admin/grafana/{path}"), so this anchors rather than matching loosely.
# Unmatched paths collapse to handler="none" (should_group_untemplated, default),
# so URL probing cannot mint one series per bogus path. Status codes group to
# 2xx/4xx/5xx; the interesting exact codes already have richer counters of their
# own (sf2_turn_outcomes_total splits the 409s by cause).
Instrumentator(
    excluded_handlers=["/metrics", "^/admin/grafana"],
).instrument(app, metric_namespace="sf2")