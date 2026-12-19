import os

import uvicorn
from starlette.applications import Starlette

from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import create_agent_card_routes, create_jsonrpc_routes
from a2a.server.tasks import InMemoryTaskStore
from a2a.types import AgentCapabilities, AgentCard, AgentInterface, AgentSkill

from executor import NarrativeDirectorExecutor
import logging

logging.basicConfig(level=logging.INFO)
HOST = os.getenv("A2A_HOST", "127.0.0.1")
PORT = int(os.getenv("A2A_PORT", "8003"))
# The URL *callers* should use. Not the same as HOST: in Docker we listen on 0.0.0.0
# but others reach us at http://narrative-director:8003.
PUBLIC_URL = os.getenv("A2A_PUBLIC_URL", f"http://127.0.0.1:{PORT}")

skill = AgentSkill(
    id="write_story_segment",
    name="Write story segment",
    description=(
        "Writes the next segment of an interactive story plus exactly 3 player choices "
        "and a progress_delta. Input: JSON with genre, user_choice ('' for the opening), "
        "progress (0-100), world_facts, characters, retrieved_lore."
    ),
    input_modes=["application/json"],
    output_modes=["application/json"],
    tags=["storytelling", "narrative", "storyforge"],
    examples=['{"genre": "cyberpunk", "user_choice": "", "progress": 0}'],
)

agent_card = AgentCard(
    name="Narrative Director",
    description="WhimsyWrite agent that writes story segments and player choices.",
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
    agent_executor=NarrativeDirectorExecutor(),
    task_store=InMemoryTaskStore(),
    agent_card=agent_card,
)

app = Starlette(routes=[
    *create_agent_card_routes(agent_card),          # GET /.well-known/agent-card.json
    *create_jsonrpc_routes(request_handler, "/"),   # POST / (JSON-RPC: SendMessage, GetTask, ...)
])

if __name__ == "__main__":
    uvicorn.run(app, host=HOST, port=PORT)