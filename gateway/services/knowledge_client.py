"""Gateway-side client for the knowledge_tools MCP server."""
from mcp import Client

from gateway.config import settings
from gateway.services.mcp_client import unwrap


async def upload_lore(text: str, genre: str, document_name: str, tier_required: str) -> bool:
    """Add one lore passage to the library.

    The MCP tool itself does no authorisation -- its docstring says the gateway
    enforces who may call it -- so this must only ever be reached through a route
    guarded by require_tier("admin").
    """
    async with Client(settings.KNOWLEDGE_TOOLS_URL) as client:
        result = await client.call_tool(
            "upload_lore",
            {
                "text": text,
                "genre": genre,
                "document_name": document_name,
                "tier_required": tier_required,
            },
        )
    return unwrap(result, "upload_lore")["result"]
