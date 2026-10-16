"""story_tools — MCP server for story generation (port 9001)."""
import os

from mcp.server import MCPServer

mcp = MCPServer("story-tools")


@mcp.tool()
def check_ending(progress: int, turn_count: int, max_turns: int) -> bool:
    """Decide whether the story should end.

    Returns True when progress reaches 100 or the turn limit for the
    user's tier has been hit.
    """
    return progress >= 100 or turn_count >= max_turns


if __name__ == "__main__":
    mcp.run(
        transport="streamable-http",
        host=os.getenv("MCP_HOST", "127.0.0.1"),
        port=int(os.getenv("MCP_PORT", "9001")),
    )