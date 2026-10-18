from pydantic import BaseModel
from gateway.orchestrator.state import StoryState
from gateway.config import settings
from gateway.services.a2a_client import call_agent
from mcp import Client
from gateway.services.mcp_client import unwrap


class NarrativeResult(BaseModel):
    story_segment: str
    choices: list[str]
    progress_delta: int   # arrives as 15.0 (protobuf Struct); Pydantic turns it back into 15


async def generate_story_turn(state: StoryState) -> dict:
    payload = {
        "genre": state["genre"],
        "user_choice": state["user_choice"],
        "progress": state["progress"],
        "world_facts": state["world_facts"],
        "characters": state["characters"],
        "retrieved_lore": state["retrieved_lore"],
    }
    data = await call_agent(settings.NARRATIVE_DIRECTOR_URL, payload)
    return NarrativeResult.model_validate(data).model_dump()

async def extract_memory(state: StoryState, story_segment: str, turn_number: int) -> dict:
    args = {
        "genre": state["genre"],
        "story_segment": story_segment,
        "user_choice": state["user_choice"],
        "turn_number": turn_number,
        "existing_facts": state["world_facts"],
        "characters": state["characters"],
    }
    async with Client(settings.STORY_TOOLS_URL) as client:
        result = await client.call_tool("extract_memory", args)
    return unwrap(result, "extract_memory")