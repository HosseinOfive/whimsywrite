"""character_tools — MCP server for story memory: world facts + characters (port 9003).

Ownership rule: this service is the ONLY writer of agent_states.world_facts
and agent_states.characters. Other services may read those columns, never write them.
"""
import json
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID
from mcp.server.mcpserver.exceptions import ToolError 
import asyncpg
from dotenv import load_dotenv
from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from pydantic import BaseModel

# Walk up from this file looking for a .env (local dev). In Docker there is
# none: compose injects the variables, so this finds nothing and does nothing.
# (.dockerignore now excludes .env from every build context, which is what makes
# "there is none" a guarantee rather than an observation.)
_env_file = next(
    (p / ".env" for p in Path(__file__).resolve().parents if (p / ".env").exists()),
    None,
)
if _env_file:
    load_dotenv(_env_file)

# One DSN, required. The f-string fallback this replaced interpolated
# os.getenv('POSTGRES_PASSWORD') -- which is None when unset, so an
# unconfigured deploy dialled `postgres:None@localhost` and failed with a
# connection error that said nothing about the real cause.
DATABASE_URL = os.getenv("DATABASE_URL")
if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL is not set; refusing to start.")


class Character(BaseModel):
    name: str
    personality: str
    relationship: str
    last_seen_turn: int



async def _init_connection(conn: asyncpg.Connection) -> None:
    """Teach every pooled connection to convert JSONB <-> Python automatically."""
    await conn.set_type_codec(
        "jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog"
    )

class TurnRecord(BaseModel):
    turn_number: int
    user_choice: str | None = None
    story_segment: str


@dataclass
class AppContext:
    pool: asyncpg.Pool


@asynccontextmanager
async def lifespan(server: MCPServer) -> AsyncIterator[AppContext]:
    pool = await asyncpg.create_pool(
        DATABASE_URL, min_size=1, max_size=5, init=_init_connection
    )
    try:
        yield AppContext(pool=pool)
    finally:
        await pool.close()


mcp = MCPServer("character-tools", lifespan=lifespan)


async def _fetch_state_column(pool: asyncpg.Pool, game_id: str, column: str):
    # `column` is only ever one of our two hard-coded names below, never user input.
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            f"SELECT {column} FROM agent_states WHERE game_id = $1", game_id
        )
    if row is None:
            raise ToolError(f"No agent state found for game {game_id}")
    return row[column]


@mcp.tool()
async def get_turn_history(game_id: UUID, ctx: Context[AppContext]) -> list[TurnRecord]:
    """Return every committed turn of a game, oldest first. Empty list if none yet."""
    pool = ctx.request_context.lifespan_context.pool
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT turn_number, user_choice, story_segment "
            "FROM turns WHERE game_id = $1 ORDER BY turn_number",
            game_id,
        )
    return [TurnRecord(**dict(r)) for r in rows]

@mcp.tool()
async def get_world_facts(game_id: str, ctx: Context[AppContext]) -> list[str]:
    """Get the world facts established so far in a game's story."""
    pool = ctx.request_context.lifespan_context.pool
    return await _fetch_state_column(pool, game_id, "world_facts")


@mcp.tool()
async def get_characters(game_id: str, ctx: Context[AppContext]) -> list[Character]:
    """Get the current cast of characters in a game, with personality and relationship to the player."""
    pool = ctx.request_context.lifespan_context.pool
    return await _fetch_state_column(pool, game_id, "characters")

@mcp.tool()
async def update_world_facts(
    game_id: str, new_facts: list[str], ctx: Context[AppContext]
) -> list[str]:
    """Append newly established world facts to a game, skipping exact duplicates.

    Returns the full updated fact list.
    """
    pool = ctx.request_context.lifespan_context.pool
    async with pool.acquire() as conn:
        updated = await conn.fetchval(
            """
            UPDATE agent_states
            SET world_facts = world_facts || (
                    SELECT COALESCE(jsonb_agg(f), '[]'::jsonb)
                    FROM jsonb_array_elements($1::jsonb) AS f
                    WHERE NOT world_facts @> jsonb_build_array(f)
                ),
                updated_at = NOW()
            WHERE game_id = $2
            RETURNING world_facts
            """,
            new_facts, game_id,
        )
    if updated is None:
        raise ToolError(f"No agent state found for game {game_id}")
    return updated

@mcp.tool()
async def update_characters(
    game_id: str, characters: list[Character], ctx: Context[AppContext]
) -> list[Character]:
    """Replace a game's full character list with the updated cast. Returns the saved list."""
    pool = ctx.request_context.lifespan_context.pool
    async with pool.acquire() as conn:
        updated = await conn.fetchval(
            """
            UPDATE agent_states
            SET characters = $1::jsonb,
                updated_at = NOW()
            WHERE game_id = $2
            RETURNING characters
            """,
            [c.model_dump() for c in characters], game_id,
        )
    if updated is None:
        raise ToolError(f"No agent state found for game {game_id}")
    return updated

if __name__ == "__main__":
    mcp.run(
        transport="streamable-http",
        host=os.getenv("MCP_HOST", "127.0.0.1"),
        port=int(os.getenv("MCP_PORT", "9003")),
    )