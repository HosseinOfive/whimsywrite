import logging
import os

import uvicorn
from starlette.applications import Starlette

from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import create_agent_card_routes, create_jsonrpc_routes
from a2a.server.tasks import InMemoryTaskStore
from a2a.types import AgentCapabilities, AgentCard, AgentInterface, AgentSkill

from agent import EndingInput, run_ending
from executor import JsonAgentExecutor

logging.basicConfig(level=logging.INFO)

HOST = os.getenv("A2A_HOST", "127.0.0.1")
PORT = int(os.getenv("A2A_PORT", "8004"))
PUBLIC_URL = os.getenv("A2A_PUBLIC_URL", f"http://127.0.0.1:{PORT}")

skill = AgentSkill(
    id="evaluate_ending",
    name="Evaluate ending",
    description=(
        "Applies a story turn's progress (clamped to 0-100) and decides whether the story ends, "
        "either at 100 progress or at the user tier's turn limit. If it ends, writes the ending. "
        "Input: JSON with game_id, user_tier, genre, turn_number, progress, progress_delta, "
        "user_choice, story_segment, world_facts, characters."
    ),
    input_modes=["application/json"],
    output_modes=["application/json"],
    tags=["storytelling", "ending", "policy", "storyforge"],
    examples=['{"user_tier": "free", "turn_number": 10, "progress": 60, "progress_delta": 15, "...": "..."}'],
)

agent_card = AgentCard(
    name="Ending Evaluator",
    description="WhimsyWrite agent that decides when a story ends and writes its ending.",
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
    agent_executor=JsonAgentExecutor("ending_evaluator", EndingInput, run_ending),
    task_store=InMemoryTaskStore(),
    agent_card=agent_card,
)

app = Starlette(routes=[
    *create_agent_card_routes(agent_card),
    *create_jsonrpc_routes(request_handler, "/"),
])

if __name__ == "__main__":
    uvicorn.run(app, host=HOST, port=PORT)