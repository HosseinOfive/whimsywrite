import asyncio
import json
from uuid import uuid4

import httpx
from a2a.client import A2ACardResolver, ClientConfig, create_client
from a2a.helpers import get_data_parts, get_message_text, new_data_part
from a2a.types import Message, Role, SendMessageRequest, TaskState

BASE_URL = "http://127.0.0.1:8003"

PAYLOAD = {
    "genre": "cyberpunk",
    "user_choice": "",
    "progress": 0,
    "world_facts": [],
    "characters": [],
    "retrieved_lore": [],
}


async def main() -> None:
    # 1. Discovery: fetch the card, exactly as the gateway will.
    async with httpx.AsyncClient() as http:
        card = await A2ACardResolver(httpx_client=http, base_url=BASE_URL).get_agent_card()
    print(f"Card: {card.name} v{card.version}, skills={[s.id for s in card.skills]}")

    # 2. Send one JSON data part, non-streaming.
    client = await create_client(agent=card, client_config=ClientConfig(streaming=False))
    message = Message(message_id=str(uuid4()), role=Role.ROLE_USER, parts=[new_data_part(PAYLOAD)])

    async for chunk in client.send_message(SendMessageRequest(message=message)):
        task = chunk.task
        print("State:", TaskState.Name(task.status.state))
        if task.status.message.parts:
            print("Status message:", get_message_text(task.status.message))
        for artifact in task.artifacts:
            for data in get_data_parts(artifact.parts):
                print(json.dumps(data, indent=2))

    await client.close()


asyncio.run(main())