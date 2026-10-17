"""Gateway-side client for the knowledge_tools MCP server."""
from mcp import Client

from gateway.config import settings
from gateway.orchestrator.state import StoryState
from gateway.services.mcp_client import unwrap

LORE_TOP_K = 3


async def search_lore(state: StoryState) -> list[str]:
    """Retrieve lore relevant to where the story is going and where it currently is."""
    recent_facts = state["world_facts"][-3:]
    query = " ".join([state["genre"], state["user_choice"], *recent_facts]).strip()

    args = {
        "query": query,
        "genre": state["genre"],
        # TRUST BOUNDARY: user_tier comes from the verified JWT (via StoryState),
        # never from user input or model output. RBAC at the lore layer is only
        # as strong as this line.
        "user_tier": state["user_tier"],
        "top_k": LORE_TOP_K,
    }
    async with Client(settings.KNOWLEDGE_TOOLS_URL) as client:
        result = await client.call_tool("search_lore", args)
    return unwrap(result, "search_lore")["result"]