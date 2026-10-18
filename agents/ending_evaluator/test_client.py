import asyncio
import json
from uuid import uuid4

import httpx
from a2a.client import A2ACardResolver, ClientConfig, create_client
from a2a.helpers import get_data_parts, get_message_text, new_data_part
from a2a.types import Message, Role, SendMessageRequest, TaskState

BASE_URL = "http://127.0.0.1:8004"
GAME = "62b82eed-f44b-4d70-8246-3d59a8244905"   # real game, so get_turn_history has data

BASE = {
    "game_id": GAME, "genre": "fantasy", "user_choice": "Hold the salt line.",
    "story_segment": "The Hollow One circles the village edge, testing the barrier.",
    "world_facts": [], "characters": [],
}
CASES = {
    "mid-story, free (expect no end)":           {"user_tier": "free", "turn_number": 3, "progress": 40, "progress_delta": 15},
    "absurd delta (expect clamp to +25, no end)": {"user_tier": "premium", "turn_number": 3, "progress": 40, "progress_delta": 80},
    "free turn 10 (expect turn_limit + ending)":  {"user_tier": "free", "turn_number": 10, "progress": 60, "progress_delta": 15},
}


async def send(card, payload: dict) -> None:
    client = await create_client(agent=card, client_config=ClientConfig(streaming=False))
    msg = Message(message_id=str(uuid4()), role=Role.ROLE_USER, parts=[new_data_part(payload)])
    try:
        async for chunk in client.send_message(SendMessageRequest(message=msg)):
            task = chunk.task
            print("  state:", TaskState.Name(task.status.state))
            if task.status.state != TaskState.TASK_STATE_COMPLETED:
                print("  reason:", get_message_text(task.status.message))
            for art in task.artifacts:
                for data in get_data_parts(art.parts):
                    print(json.dumps(data, indent=2))
    finally:
        await client.close()


async def main() -> None:
    async with httpx.AsyncClient() as http:
        card = await A2ACardResolver(httpx_client=http, base_url=BASE_URL).get_agent_card()
    for name, case in CASES.items():
        print(f"\n=== {name} ===")
        await send(card, {**BASE, **case})


asyncio.run(main())
