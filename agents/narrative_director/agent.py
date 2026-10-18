import os
from typing import Any

from mcp import Client
from pydantic import BaseModel, Field

# Default works for local dev; docker-compose will override with the service name.
STORY_TOOLS_URL = os.getenv("STORY_TOOLS_URL", "http://127.0.0.1:9001/mcp")


class NarrativeInput(BaseModel):
    """Exactly what this agent needs to write a segment, and nothing more."""
    genre: str
    user_choice: str = ""                       # "" = opening scene
    progress: int = Field(ge=0, le=100)
    world_facts: list[str] = []
    characters: list[dict[str, Any]] = []
    retrieved_lore: list[str] = []


class NarrativeOutput(BaseModel):
    story_segment: str
    choices: list[str]
    progress_delta: int


async def run_narrative(req: NarrativeInput) -> NarrativeOutput:
    async with Client(STORY_TOOLS_URL) as client:
        result = await client.call_tool("generate_story", req.model_dump())
    if result.is_error:
        raise RuntimeError(f"generate_story failed: {result.content}")
    return NarrativeOutput.model_validate(result.structured_content)