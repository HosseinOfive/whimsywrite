"""Gateway-side client for the story_tools MCP server."""
from mcp import Client

from gateway.config import settings
from gateway.orchestrator.state import StoryState
from gateway.services.mcp_client import unwrap


async def generate_story_turn(state: StoryState) -> dict:
    args = {
        "genre": state["genre"],
        "user_choice": state["user_choice"],
        "progress": state["progress"],
        "world_facts": state["world_facts"],
        "characters": state["characters"],
        "retrieved_lore": state["retrieved_lore"],
    }
    async with Client(settings.STORY_TOOLS_URL) as client:
        result = await client.call_tool("generate_story", args)
    return unwrap(result, "generate_story")


async def extract_memory(state: StoryState, story_segment: str, turn_number: int) -> dict:
    args = {
        "genre": state["genre"],
        "story_segment": story_segment,
        "user_choice": state["user_choice"],
        "turn_number": turn_number,
        "existing_facts": state["world_facts"],
        "characters": state["characters"],
    }
    async with Client(settings.STORY_TOOLS_URL) as client:
        result = await client.call_tool("extract_memory", args)
    return unwrap(result, "extract_memory")