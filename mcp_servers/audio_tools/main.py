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
    cache = redis.from_url(os.environ["REDIS_URL"], decode_responses=True)
    try:
        yield AppContext(cache=cache)
    finally:
        await cache.aclose()


mcp = MCPServer("audio-tools", lifespan=lifespan)


@mcp.tool()
async def generate_narration(
    turn_id: UUID, text: str, genre: str, ctx: Context[AppContext]
) -> str:
    """Return the audio file path for a story turn's narration, generating it only if needed."""
    cache = ctx.request_context.lifespan_context.cache
    key = f"audio:{turn_id}"

    # 1. Fast path: Redis knows where it is, and the file is really there.
    cached_path = await cache.get(key)
    if cached_path and Path(cached_path).exists():
        return cached_path

    # 2. File exists but the index expired: re-index it, don't pay for TTS again.
    path = AUDIO_DIR / f"{turn_id}.mp3"
    if not path.exists():
        speech = await client.audio.speech.create(
            model="gpt-4o-mini-tts",
            voice="onyx",
            input=text,
            instructions=NARRATOR_STYLE.get(genre, "Narrate clearly and expressively."),
        )
        path.write_bytes(speech.content)

    await cache.set(key, str(path), ex=CACHE_TTL_SECONDS)
    return str(path)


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