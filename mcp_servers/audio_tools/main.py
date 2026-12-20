"""audio_tools — MCP server for TTS narration with Redis-backed caching (port 9004)."""
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

import redis.asyncio as redis
from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from openai import AsyncOpenAI
import asyncio
import logging
import secrets

from redis.exceptions import RedisError

from fake import FAKE_LLM, fake_speech_bytes
from spend_caps import CAP_ERROR_PREFIX, CapReached, CapUnavailable, reserve
from metrics import AUDIO_REQUESTS, FAKE_TTS_CALLS, REDIS_FAIL_OPEN, TTS_MODEL, record_tts
from prometheus_client import generate_latest, CONTENT_TYPE_LATEST
from starlette.requests import Request
from starlette.responses import Response

logging.basicConfig(level=logging.INFO, format="%(levelname)s:     %(name)s - %(message)s")
logger = logging.getLogger("audio_tools")

LOCK_TTL_SECONDS = 60          # well above a TTS call; a crashed holder can't block forever
WAIT_TIMEOUT_SECONDS = 30
POLL_INTERVAL_SECONDS = 0.25

# Delete the lock only if it still holds OUR token (atomic inside Redis).
_RELEASE_IF_OWNER = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('del', KEYS[1])
end
return 0
"""
# Narration's own daily cap, counted with the same Lua script the gateway uses
# for turns but under its own key, because the two have very different unit
# costs: narrating one 80-word segment costs about $0.0078 at gpt-4o-mini-tts's
# $0.015/minute, which is roughly 1.5x the ~$0.0053 of the turn that produced it.
# A shared cap would let audio quietly eat the turn budget.
NARRATION_CAP = "daily_narration"


def _narration_cap_limit() -> int:
    """Parsed here, not in a config module, because audio-tools has none -- and
    parsed with the SAME strictness as gateway/config.py's required_int, for the
    same reason: every lax reading of a cap fails in the expensive direction.

    The allowlist is the project-wide one: outside development and test the
    variable must be set, or the server refuses to start.
    """
    raw = os.getenv("DAILY_NARRATION_CAP")
    app_env = os.getenv("APP_ENV", "")
    is_dev = app_env in ("development", "test")
    if raw is None or raw.strip() == "":
        if is_dev:
            return 10_000   # far above anything dev or the e2e suite can reach
        raise RuntimeError(
            f"DAILY_NARRATION_CAP is not set and APP_ENV={app_env or '<unset>'} "
            f"is not one of ['development', 'test']; refusing to start."
        )
    try:
        value = int(raw.strip())
    except ValueError:
        raise RuntimeError(
            f"DAILY_NARRATION_CAP={raw!r} is not an integer "
            f"(APP_ENV={app_env or '<unset>'}); refusing to start."
        ) from None
    if value < 1:
        raise RuntimeError(
            f"DAILY_NARRATION_CAP={value} is below the minimum of 1 "
            f"(APP_ENV={app_env or '<unset>'}); a cap of 0 or less is refused "
            f"rather than read as 'unlimited'. Refusing to start."
        )
    return value


# Resolved at import, so a bad value kills the container on boot rather than on
# the first premium reader's narration.
DAILY_NARRATION_CAP = _narration_cap_limit()

AUDIO_DIR = Path(os.getenv("AUDIO_DIR", "/audio"))
CACHE_TTL_SECONDS = 24 * 60 * 60

# Never constructed under FAKE_LLM: the stack must start with no OpenAI key.
client = None if FAKE_LLM else AsyncOpenAI()

NARRATOR_STYLE = {
    "horror": "Narrate slowly and quietly, with mounting dread.",
    "fantasy": "Narrate like an epic audiobook: warm, grand, and measured.",
    "cyberpunk": "Narrate in a cool, gritty noir tone.",
}


@dataclass
class AppContext:
    cache: redis.Redis


@asynccontextmanager
async def lifespan(server: MCPServer) -> AsyncIterator[AppContext]:
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    cache = redis.from_url(
        os.environ["REDIS_URL"],
        decode_responses=True,
        socket_connect_timeout=1,
        socket_timeout=1,
    )    
    try:
        yield AppContext(cache=cache)
    finally:
        await cache.aclose()


mcp = MCPServer("audio-tools", lifespan=lifespan)


async def _index(cache: redis.Redis, key: str, path: Path) -> None:
    """Best-effort: record where the file is. The file itself is the source of truth."""
    try:
        await cache.set(key, str(path), ex=CACHE_TTL_SECONDS)
    except RedisError:
        REDIS_FAIL_OPEN.labels("audio_index").inc()
        logger.warning("Redis unavailable; could not index %s", path.name)


async def _wait_for_file(cache: redis.Redis, lock_key: str, path: Path) -> str:
    """Another request is generating this narration: wait for its file instead of paying again."""
    logger.info("waiting for in-flight narration %s", path.name)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + WAIT_TIMEOUT_SECONDS
    while loop.time() < deadline:
        if path.exists():          # safe: files only appear via atomic rename, so never half-written
            return str(path)
        try:
            # The holder releases the lock only AFTER the rename. Lock gone + no file = it failed.
            if not await cache.exists(lock_key) and not path.exists():
                raise RuntimeError(f"In-flight narration for {path.name} failed")
        except RedisError:
            pass                   # can't tell; keep polling until the deadline
        await asyncio.sleep(POLL_INTERVAL_SECONDS)
    raise TimeoutError(f"Timed out waiting for narration {path.name}")


@mcp.tool()
async def generate_narration(
    turn_id: UUID, text: str, genre: str, ctx: Context[AppContext],
    user_tier: str = "unknown",
) -> str:
    """Return the audio file path for a story turn's narration, generating it only if needed.

    user_tier is injected by the gateway from the JWT, for cost attribution only.
    """
    cache = ctx.request_context.lifespan_context.cache
    key = f"audio:{turn_id}"
    path = AUDIO_DIR / f"{turn_id}.mp3"

    # 1. Fast path: Redis knows where it is and the file is really there.
    try:
        cached_path = await cache.get(key)
    except RedisError:
        REDIS_FAIL_OPEN.labels("audio_lookup").inc()
        logger.warning("Redis unavailable; skipping cache lookup for %s", turn_id)
        cached_path = None
    if cached_path and Path(cached_path).exists():
        AUDIO_REQUESTS.labels("hit").inc()
        return cached_path

    # 2. File exists but the index expired (or Redis is down): don't pay for TTS again.
    if path.exists():
        await _index(cache, key, path)
        AUDIO_REQUESTS.labels("hit_file").inc()
        return str(path)

    # 3. Need to generate. Take the lock so concurrent requests don't all pay.
    lock_key = f"lock:audio:{turn_id}"
    token = secrets.token_hex(16)
    try:
        have_lock = bool(await cache.set(lock_key, token, nx=True, ex=LOCK_TTL_SECONDS))
        redis_ok = True
    except RedisError:
        REDIS_FAIL_OPEN.labels("audio_lock").inc()
        logger.warning("Redis unavailable; generating %s without lock (fail open)", turn_id)
        have_lock, redis_ok = False, False

    if redis_ok and not have_lock:
        waited = await _wait_for_file(cache, lock_key, path)
        AUDIO_REQUESTS.labels("waited").inc()
        return waited

    try:
        # Double-check: the previous holder may have finished between our miss and our lock.
        result = "hit_after_lock"
        if not path.exists():
            result = "generated"
            # THE confirmed cache miss, and the only branch that spends money.
            # Everything above -- the index hit, the file hit, the wait for
            # another request's generation, and this double-check itself -- is
            # free, so none of it may consume the day's allowance. Reserving at
            # the top of the tool instead would have cache hits exhausting a cap
            # that no TTS call was ever made against.
            #
            # Reserved on the FAKE path too. The end-to-end suite then exercises
            # the real mechanism rather than leaving it dead code that first runs
            # in production; the dev default is far above what the suite can
            # reach, so it cannot trip by accident.
            try:
                await reserve(cache, NARRATION_CAP, DAILY_NARRATION_CAP)
            except CapReached as exc:
                raise ToolError(
                    f"{CAP_ERROR_PREFIX}daily_narration_cap:{exc.resets_at.isoformat()}"
                ) from None
            except CapUnavailable:
                raise ToolError(f"{CAP_ERROR_PREFIX}narration_unavailable") from None
            logger.info("TTS generate %s", turn_id)
            if FAKE_LLM:
                FAKE_TTS_CALLS.labels("generate_narration").inc()
                audio = fake_speech_bytes()
            else:
                speech = await client.audio.speech.create(
                    model=TTS_MODEL,
                    voice="onyx",
                    input=text,
                    instructions=NARRATOR_STYLE.get(genre, "Narrate clearly and expressively."),
                )
                # Billed the moment the call returned, so record before the write.
                record_tts(TTS_MODEL, text, user_tier)
                audio = speech.content
            # Atomic write: readers see no file or the whole file, never a partial mp3.
            tmp = AUDIO_DIR / f"{turn_id}.{token}.tmp"
            tmp.write_bytes(audio)
            tmp.replace(path)
        await _index(cache, key, path)
        AUDIO_REQUESTS.labels(result).inc()
        return str(path)
    finally:
        if have_lock:
            try:
                await cache.eval(_RELEASE_IF_OWNER, 1, lock_key, token)
            except RedisError:
                REDIS_FAIL_OPEN.labels("audio_release").inc()
                logger.warning("Could not release %s; it expires in %ss", lock_key, LOCK_TTL_SECONDS)

@mcp.tool()
async def get_cached_audio(turn_id: UUID, ctx: Context[AppContext]) -> str | None:
    """Return the audio path for a turn if it has already been generated, else None."""
    cache = ctx.request_context.lifespan_context.cache
    cached_path = await cache.get(f"audio:{turn_id}")
    return cached_path if cached_path and Path(cached_path).exists() else None

@mcp.custom_route("/metrics", methods=["GET"])
async def metrics(request: Request) -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


if __name__ == "__main__":
    mcp.run(
        transport="streamable-http",
        host=os.getenv("MCP_HOST", "127.0.0.1"),
        port=int(os.getenv("MCP_PORT", "9004")),
    )