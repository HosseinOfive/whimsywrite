"""Manual smoke test for the story_tools MCP server. Run while main.py is up."""
import asyncio

from mcp import Client

SERVER_URL = "http://127.0.0.1:9001/mcp"


async def main() -> None:
    async with Client(SERVER_URL) as client:
        # 1. Discovery: what does this server offer?
        tools = await client.list_tools()
        for tool in tools.tools:
            print(tool.model_dump_json(indent=2))

        # 2. Call a tool by name with a dict of arguments.
        result = await client.call_tool(
            "check_ending", {"progress": 45, "turn_count": 3, "max_turns": 10}
        )
        print("progress 45, turn 3/10 ->", result.structured_content)

        result = await client.call_tool(
            "check_ending", {"progress": 105, "turn_count": 7, "max_turns": 10}
        )
        print("progress 105, turn 7/10 ->", result.structured_content)
        result = await client.call_tool(
                "generate_story",
            {
                "genre": "cyberpunk",
                "user_choice": "",
                "progress": 0,
                "world_facts": [],
                "characters": [],
                "retrieved_lore": [],
            },
        )
        print("generate_story ->", result.structured_content)
        result = await client.call_tool("extract_memory", {
            "genre": "cyberpunk",
            "story_segment": (
                "You slip into the alley where Kira Dashwood waits, jacked into a "
                "stolen MegaCorp terminal. She hands you a glowing access key. "
                "'Lose this and we're both dead,' she says. Behind you, a corporate "
                "enforcer named Vex steps out of the rain, blade humming."
            ),
            "user_choice": "Investigate the alley.",
            "turn_number": 2,
            "existing_facts": ["Neo-Tokyo's rain never stops"],
            "characters": [{
                "name": "Kira Dashwood", "personality": "sharp, guarded netrunner",
                "relationship": "unknown", "last_seen_turn": 1,
            }],
        })
        print("extract_memory ->", result.structured_content)
asyncio.run(main())