from typing import Literal

from pydantic import BaseModel

from gateway.config import settings
from gateway.orchestrator.state import StoryState
from gateway.services.a2a_client import call_agent


class EndingResult(BaseModel):
    progress: int                    # arrives as 55.0; becomes 55
    should_end: bool
    ending_type: Literal["progress_100", "turn_limit"] | None = None
    ending_summary: str | None = None


async def evaluate_ending(state: StoryState, story: dict, turn_number: int) -> EndingResult:
    payload = {
        "game_id": str(state["game_id"]),
        "user_tier": state["user_tier"],          # from the JWT, never from user or model input
        "genre": state["genre"],
        "turn_number": turn_number,
        "progress": state["progress"],
        "progress_delta": story["progress_delta"],
        "user_choice": state["user_choice"],
        "story_segment": story["story_segment"],
        "world_facts": state["world_facts"],
        "characters": state["characters"],
    }
    return EndingResult.model_validate(await call_agent(settings.ENDING_EVALUATOR_URL, payload))