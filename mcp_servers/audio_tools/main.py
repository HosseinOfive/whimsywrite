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
from openai import AsyncOpenAI
import asyncio
import logging
import secrets

from redis.exceptions import RedisError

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
AUDIO_DIR = Path(os.getenv("AUDIO_DIR", "/audio"))
CACHE_TTL_SECONDS = 24 * 60 * 60

client = AsyncOpenAI()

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
    turn_id: UUID, text: str, genre: str, ctx: Context[AppContext]
) -> str:
    """Return the audio file path for a story turn's narration, generating it only if needed."""
    cache = ctx.request_context.lifespan_context.cache
    key = f"audio:{turn_id}"
    path = AUDIO_DIR / f"{turn_id}.mp3"

    # 1. Fast path: Redis knows where it is and the file is really there.
    try:
        cached_path = await cache.get(key)
    except RedisError:
        logger.warning("Redis unavailable; skipping cache lookup for %s", turn_id)
        cached_path = None
    if cached_path and Path(cached_path).exists():
        return cached_path

    # 2. File exists but the index expired (or Redis is down): don't pay for TTS again.
    if path.exists():
        await _index(cache, key, path)
        return str(path)

    # 3. Need to generate. Take the lock so concurrent requests don't all pay.
    lock_key = f"lock:audio:{turn_id}"
    token = secrets.token_hex(16)
    try:
        have_lock = bool(await cache.set(lock_key, token, nx=True, ex=LOCK_TTL_SECONDS))
        redis_ok = True
    except RedisError:
        logger.warning("Redis unavailable; generating %s without lock (fail open)", turn_id)
        have_lock, redis_ok = False, False

    if redis_ok and not have_lock:
        return await _wait_for_file(cache, lock_key, path)

    try:
        # Double-check: the previous holder may have finished between our miss and our lock.
        if not path.exists():
            logger.info("TTS generate %s", turn_id)
            speech = await client.audio.speech.create(
                model="gpt-4o-mini-tts",
                voice="onyx",
                input=text,
                instructions=NARRATOR_STYLE.get(genre, "Narrate clearly and expressively."),
            )
            # Atomic write: readers see no file or the whole file, never a partial mp3.
            tmp = AUDIO_DIR / f"{turn_id}.{token}.tmp"
            tmp.write_bytes(speech.content)
            tmp.replace(path)
        await _index(cache, key, path)
        return str(path)
    finally:
        if have_lock:
            try:
                await cache.eval(_RELEASE_IF_OWNER, 1, lock_key, token)
            except RedisError:
                logger.warning("Could not release %s; it expires in %ss", lock_key, LOCK_TTL_SECONDS)

@mcp.tool()
async def get_cached_audio(turn_id: UUID, ctx: Context[AppContext]) -> str | None:
    """Return the audio path for a turn if it has already been generated, else None."""
    cache = ctx.request_context.lifespan_context.cache
    cached_path = await cache.get(f"audio:{turn_id}")
    return cached_path if cached_path and Path(cached_path).exists() else None


if __name__ == "__main__":
    mcp.run(
        transport="streamable-http",
        host=os.getenv("MCP_HOST", "127.0.0.1"),
        port=int(os.getenv("MCP_PORT", "9004")),
    )