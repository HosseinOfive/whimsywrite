"""Smoke test for character_tools. Run while main.py is up."""
import asyncio

from mcp import Client

SERVER_URL = "http://127.0.0.1:9003/mcp"
GAME_ID = "713aa851-a054-4ebc-a5ef-26e509dfd6b8"   # your Test Run game
FAKE_ID = "00000000-0000-0000-0000-000000000000"


async def main() -> None:
    async with Client(SERVER_URL) as client:
        tools = await client.list_tools()
        print("tools:", [t.name for t in tools.tools])

        for tool in ("get_world_facts", "get_characters"):
            result = await client.call_tool(tool, {"game_id": GAME_ID})
            print(f"{tool} ->", result.structured_content)

        result = await client.call_tool("get_world_facts", {"game_id": FAKE_ID})
        print("missing game -> is_error:", result.is_error, result.content)


asyncio.run(main())