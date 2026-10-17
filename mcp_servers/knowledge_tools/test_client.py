"""Smoke test for knowledge_tools. Run while main.py is up."""
import asyncio

from mcp import Client

SERVER_URL = "http://127.0.0.1:9002/mcp"


async def main() -> None:
    async with Client(SERVER_URL) as client:
        tools = await client.list_tools()
        print("tools:", [t.name for t in tools.tools])

        async def search(query, genre, tier):
            r = await client.call_tool("search_lore", {"query": query, "genre": genre, "user_tier": tier})
            return r.structured_content if not r.is_error else f"ERROR: {r.content}"

        print("cyberpunk / free    ->", await search("who controls the power grid", "cyberpunk", "free"))
        print("horror / free       ->", await search("what are the hollow ones", "horror", "free"))
        print("horror / premium    ->", await search("what are the hollow ones", "horror", "premium"))
        print("horror / superadmin ->", await search("hollow ones", "horror", "superadmin"))

        await client.call_tool("upload_lore", {
            "text": "The Undercity flooded decades ago; only smugglers know the dry tunnels.",
            "genre": "cyberpunk", "document_name": "city_layout",
        })
        print("after upload        ->", await search("undercity tunnels", "cyberpunk", "free"))


asyncio.run(main())