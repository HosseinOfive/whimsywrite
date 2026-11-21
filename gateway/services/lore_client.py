from pydantic import BaseModel

from gateway.config import settings
from gateway.orchestrator.state import StoryState
from gateway.services.a2a_client import call_agent

class LoreResult(BaseModel):
    retrieved_lore: list[str]

async def search_lore(state: StoryState) -> list[str]:
    payload = {
        "genre": state["genre"],
        "user_tier": state["user_tier"],
        "user_choice": state["user_choice"],
        "world_facts": state["world_facts"],
    }
    data = await call_agent(settings.WORLD_BUILDER_URL, payload)
    return LoreResult.model_validate(data).retrieved_lore