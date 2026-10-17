"""Gateway-side client for the character_tools MCP server."""
from mcp import Client

from gateway.config import settings
from gateway.services.mcp_client import unwrap


async def save_memory(game_id: str, new_facts: list[str], characters: list[dict]) -> None:
    """Persist one turn's memory changes. One session, two tool calls."""
    async with Client(settings.CHARACTER_TOOLS_URL) as client:
        if new_facts:
            result = await client.call_tool(
                "update_world_facts", {"game_id": game_id, "new_facts": new_facts}
            )
            unwrap(result, "update_world_facts")

        result = await client.call_tool(
            "update_characters", {"game_id": game_id, "characters": characters}
        )
        unwrap(result, "update_characters")