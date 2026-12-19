import logging
import os
import uvicorn
from starlette.applications import Starlette

from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import create_agent_card_routes, create_jsonrpc_routes
from a2a.server.tasks import InMemoryTaskStore
from a2a.types import AgentCapabilities, AgentCard, AgentInterface, AgentSkill

from agent import WorldInput, run_world
from executor import JsonAgentExecutor


logging.basicConfig(level=logging.INFO)

A2A_HOST = os.getenv("A2A_HOST", "127.0.0.1")
A2A_PORT = int(os.getenv("A2A_PORT", 8001))
PUBLIC_URL = os.getenv("A2A_PUBLIC_URL", f"http://127.0.0.1:{A2A_PORT}")


skill = AgentSkill(
    id="retrieve_lore",
    name="Retrieve lore",
    description=(
        "Builds a lore search from the player's choice and recent world facts, and returns "
        "relevant lore chunks for the genre, filtered to what the user's tier may access. "
        "Input: JSON with genre, user_tier, user_choice, world_facts."
    ),
    input_modes=["application/json"],
    output_modes=["application/json"],
    tags=["rag", "lore", "worldbuilding", "storyforge"],
    examples=['{"genre": "cyberpunk", "user_tier": "free", "user_choice": "Hack the grid"}'],
)

agent_card = AgentCard(
    name="World Builder",
    description="WhimsyWrite agent that retrieves genre lore relevant to the current story moment.",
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
    agent_executor=JsonAgentExecutor("world_builder", WorldInput, run_world),
    task_store=InMemoryTaskStore(),
    agent_card=agent_card,
)

app = Starlette(routes=[
    *create_agent_card_routes(agent_card),
    *create_jsonrpc_routes(request_handler, "/"),
])

if __name__ == "__main__":
    uvicorn.run(app, host=A2A_HOST, port=A2A_PORT)