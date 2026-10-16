"""Gateway-side client for the story_tools MCP server.

Keeps the exact signature of the old Phase 2 engine, so the turn route
doesn't change: StoryState in -> {story_segment, choices, progress_delta} out.
"""
from mcp import Client

from gateway.config import settings
from gateway.orchestrator.state import StoryState


async def generate_story_turn(state: StoryState) -> dict:
    # Translate gateway-internal state into the tool's public contract:
    # send only the six fields the tool declares, nothing else.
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

    # A tool that raises doesn't crash the client; it returns an error result.
    # Turn that back into an exception so the route fails loudly, not silently.
    if result.is_error:
        raise RuntimeError(f"story_tools.generate_story failed: {result.content}")

    return result.structured_content