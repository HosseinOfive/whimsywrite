from gateway.config import settings
from gateway.orchestrator.state import StoryState
from gateway.services.a2a_client import call_agent


async def update_memory(state: StoryState, story_segment: str, turn_number: int) -> dict:
    """Post-commit memory maintenance, delegated to the Character Director. Best-effort at the call site."""
    payload = {
        "game_id": str(state["game_id"]),
        "user_tier": state["user_tier"],       # from the JWT, never from user or model input
        "genre": state["genre"],
        "turn_number": turn_number,
        "user_choice": state["user_choice"],
        "story_segment": story_segment,
        "world_facts": state["world_facts"],
        "characters": state["characters"],
    }
    return await call_agent(settings.CHARACTER_DIRECTOR_URL, payload)