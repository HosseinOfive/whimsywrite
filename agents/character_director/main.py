import logging
import os

import uvicorn
from starlette.applications import Starlette

from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import create_agent_card_routes, create_jsonrpc_routes
from a2a.server.tasks import InMemoryTaskStore
from a2a.types import AgentCapabilities, AgentCard, AgentInterface, AgentSkill

from agent import MemoryInput, run_memory
from executor import JsonAgentExecutor

logging.basicConfig(level=logging.INFO)

HOST = os.getenv("A2A_HOST", "127.0.0.1")
PORT = int(os.getenv("A2A_PORT", "8002"))
PUBLIC_URL = os.getenv("A2A_PUBLIC_URL", f"http://127.0.0.1:{PORT}")

skill = AgentSkill(
    id="update_story_memory",
    name="Update story memory",
    description=(
        "After a story turn is committed, extracts new durable world facts and the updated "
        "character cast from the segment, and saves both. Returns the full updated memory. "
        "Input: JSON with game_id, genre, turn_number, user_choice, story_segment, "
        "world_facts, characters."
    ),
    input_modes=["application/json"],
    output_modes=["application/json"],
    tags=["memory", "characters", "continuity", "storyforge"],
    examples=['{"game_id": "...", "turn_number": 4, "story_segment": "..."}'],
)

agent_card = AgentCard(
    name="Character Director",
    description="WhimsyWrite agent that keeps the story's world facts and characters consistent across turns.",
    version="0.1.0",
    default_input_modes=["application/json"],
    default_output_modes=["application/json"],
    capabilities=AgentCapabilities(streaming=False),
    supported_interfaces=[
        AgentInterface(protocol_binding="JSONRPC", url=PUBLIC_URL, protocol_version="1.0"),
    ],
    skills=[skill],
)

request_handler = DefaultRequestHandler(
    agent_executor=JsonAgentExecutor("character_director", MemoryInput, run_memory),
    task_store=InMemoryTaskStore(),
    agent_card=agent_card,
)

app = Starlette(routes=[
    *create_agent_card_routes(agent_card),
    *create_jsonrpc_routes(request_handler, "/"),
])

if __name__ == "__main__":
    uvicorn.run(app, host=HOST, port=PORT)