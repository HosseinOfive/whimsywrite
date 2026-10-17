"""Smoke test for audio_tools. Run while the container is up."""
import asyncio
import time

from mcp import Client

SERVER_URL = "http://127.0.0.1:9004/mcp"
TURN_ID = "11111111-1111-1111-1111-111111111111"   # any UUID works for this test


async def main() -> None:
    async with Client(SERVER_URL) as client:
        for attempt in ("first (miss)", "second (hit)"):
            start = time.perf_counter()
            r = await client.call_tool("generate_narration", {
                "turn_id": TURN_ID,
                "text": "The torch guttered. Something in the dark had learned your name.",
                "genre": "horror",
            })
            elapsed = time.perf_counter() - start
            print(f"{attempt}: {r.structured_content}  ({elapsed:.2f}s)")

        r = await client.call_tool("generate_narration", {
            "turn_id": "../../app/main", "text": "x", "genre": "horror",
        })
        print("path traversal attempt -> is_error:", r.is_error)


asyncio.run(main())