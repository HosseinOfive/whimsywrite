"""Gateway-side client for the audio_tools MCP server."""
from mcp import Client

from gateway.config import settings
from gateway.services.mcp_client import unwrap


async def get_narration_path(turn_id: str, text: str, genre: str, user_tier: str) -> str:
    async with Client(settings.AUDIO_TOOLS_URL) as client:
        result = await client.call_tool(
            "generate_narration",
            {"turn_id": turn_id, "text": text, "genre": genre, "user_tier": user_tier},
        )
    return unwrap(result, "generate_narration")["result"]