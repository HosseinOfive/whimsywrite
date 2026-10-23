import os
from typing import  Literal

from mcp import Client
from pydantic import BaseModel

KNOWLEDGE_TOOLS_URL = os.getenv("KNOWLEDGE_TOOLS_URL", "http://localhost:9000/mcp")
LORE_TOP_K = 3
RECENT_FACTS = 3

Tier = Literal["free", "premium", "admin"]



class WorldInput(BaseModel):
    genre: str
    user_tier: Tier
    user_choice: str = ""
    world_facts: list[str] = []


class WorldOutput(BaseModel):
    retrieved_lore: list[str]



def built_query(req: WorldInput) -> WorldOutput:
    "what is the player doing now + most recent facts as a search query"
    parts = [req.genre, req.user_choice, *req.world_facts[-RECENT_FACTS:]]
    return " ".join(p for p in parts if p)


async def run_world(req: WorldInput) -> WorldOutput:
    async with Client(KNOWLEDGE_TOOLS_URL) as client:
        result = await client.call_tool("search_lore", {
            "query": built_query(req),
            "genre": req.genre,
            "user_tier": req.user_tier,
            "top_k": LORE_TOP_K
        })
    if result.is_error:
        raise RuntimeError(f"search_lore failed: {result.error}")
    return WorldOutput(retrieved_lore=result.structured_content["result"])

