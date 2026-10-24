from pydantic import BaseModel
from gateway.orchestrator.state import StoryState
from gateway.config import settings
from gateway.services.a2a_client import call_agent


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
        "user_tier": state["user_tier"],     # trusted: from the JWT; the agent injects it into tool calls
    }
    data = await call_agent(settings.NARRATIVE_DIRECTOR_URL, payload)
    return NarrativeResult.model_validate(data).model_dump()

