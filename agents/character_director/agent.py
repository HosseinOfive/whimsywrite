import os
from typing import Any, Literal
from uuid import UUID

from mcp import Client
from pydantic import BaseModel, Field

STORY_TOOLS_URL = os.getenv("STORY_TOOLS_URL", "http://127.0.0.1:9001/mcp")
CHARACTER_TOOLS_URL = os.getenv("CHARACTER_TOOLS_URL", "http://127.0.0.1:9003/mcp")

Tier = Literal["free", "premium", "admin"]


class MemoryInput(BaseModel):
    game_id: UUID                       # from the gateway, AFTER its ownership check
    user_tier: Tier                     # from the JWT via the gateway, never from a model
    genre: str
    turn_number: int = Field(ge=1)
    user_choice: str = ""
    story_segment: str                  # the committed turn's text
    world_facts: list[str] = []         # memory as it was BEFORE this turn
    characters: list[dict[str, Any]] = []


class MemoryOutput(BaseModel):
    world_facts: list[str]              # full list after the update (deduped by character-tools)
    characters: list[dict[str, Any]]    # full cast after the update


def _result(r, tool: str):
    if r.is_error:
        raise RuntimeError(f"{tool} failed: {r.content}")
    sc = r.structured_content
    return sc["result"] if "result" in sc else sc


async def run_memory(req: MemoryInput) -> MemoryOutput:
    # 1. Analysis: what did this turn change? (cheap model, inside story-tools)
    async with Client(STORY_TOOLS_URL) as c:
        update = _result(await c.call_tool("extract_memory", {
            "genre": req.genre,
            "story_segment": req.story_segment,
            "user_choice": req.user_choice,
            "turn_number": req.turn_number,
            "existing_facts": req.world_facts,
            "characters": req.characters,
            "user_tier": req.user_tier,
        }), "extract_memory")

    # 2. Persistence: one session, two writes. character-tools is the only writer of these columns.
    game_id = str(req.game_id)
    async with Client(CHARACTER_TOOLS_URL) as c:
        facts = req.world_facts
        if update["new_facts"]:          # skip the write when nothing is new
            facts = _result(await c.call_tool("update_world_facts", {
                "game_id": game_id, "new_facts": update["new_facts"],
            }), "update_world_facts")
        cast = _result(await c.call_tool("update_characters", {
            "game_id": game_id, "characters": update["characters"],
        }), "update_characters")

    return MemoryOutput(world_facts=facts, characters=cast)