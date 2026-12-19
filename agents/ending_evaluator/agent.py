import logging
import os
from typing import Any, Literal
from uuid import UUID

from mcp import Client
from pydantic import BaseModel, Field

STORY_TOOLS_URL = os.getenv("STORY_TOOLS_URL", "http://127.0.0.1:9001/mcp")
CHARACTER_TOOLS_URL = os.getenv("CHARACTER_TOOLS_URL", "http://127.0.0.1:9003/mcp")

logger = logging.getLogger("ending_evaluator")

Tier = Literal["free", "premium", "admin"]
EndingType = Literal["progress_100", "turn_limit"]

# Fail CLOSED, for the same reason as the tool servers' FAKE_LLM guard: a host
# that never sets APP_ENV (Elastic Beanstalk, a half-finished task definition)
# must not be the one place the override slips through. Only an environment that
# names itself development or test may shorten a free player's story.
_OVERRIDE_IS_ALLOWED_IN = frozenset({"development", "test"})

APP_ENV = os.getenv("APP_ENV", "")

# Ending policy lives with the agent that owns endings. None = no limit
# (clearer than the spec's magic number 999).
#
# MAX_TURNS_FREE exists for one thing: the @live end-to-end smoke test, which
# pays OpenAI for real turns and needs turn_limit to fire after two of them
# instead of ten. It refuses to load in production rather than silently cutting
# every free player's story short -- a limit is a product decision, and an env
# var is not where product decisions should be able to hide.
_free_limit_override = os.getenv("MAX_TURNS_FREE")
if _free_limit_override and APP_ENV not in _OVERRIDE_IS_ALLOWED_IN:
    raise RuntimeError(
        f"MAX_TURNS_FREE is set with APP_ENV={APP_ENV or '<unset>'}. The "
        f"override exists for the end-to-end suite and loads only when APP_ENV "
        f"is one of {sorted(_OVERRIDE_IS_ALLOWED_IN)}; refusing to start."
    )

MAX_TURNS: dict[str, int | None] = {
    "free": int(_free_limit_override) if _free_limit_override else 10,
    "premium": None,
    "admin": None,
}

# Sanity bounds on a single beat. Structured outputs guarantee progress_delta is
# an int, not that it's sensible; a model saying +80 shouldn't end a story in one
# turn, and one saying 0 would stall it forever (progress_100 unreachable).
# story-tools clamps first, at the point that prompted for the range; this is the
# independent check at our own trust boundary, since the number reaches us over
# A2A from another service. Both constants MUST mirror story-tools'
# PROGRESS_MIN/PROGRESS_MAX -- a known duplication across the service boundary.
#
# 12-25 is a DELIBERATE deviation from spec section 6 (which says 5-15), not a
# testing leftover: at 5-15 a free player's 10-turn story almost always ends on
# `turn_limit` rather than reaching progress_100. The reasoning lives in full
# beside story-tools' PROGRESS_MIN/PROGRESS_MAX. Change both or neither.
MIN_DELTA = 12
MAX_DELTA = 25


class EndingInput(BaseModel):
    game_id: UUID
    user_tier: Tier                          # from the JWT via the gateway, never from a model
    genre: str
    turn_number: int = Field(ge=1)           # number of the turn being evaluated
    progress: int = Field(ge=0, le=100)      # progress BEFORE this turn
    progress_delta: int
    user_choice: str = ""
    story_segment: str                       # this turn's text: not committed yet
    world_facts: list[str] = []
    characters: list[dict[str, Any]] = []


class EndingOutput(BaseModel):
    progress: int                            # new, clamped progress
    should_end: bool
    ending_type: EndingType | None = None
    ending_summary: str | None = None        # None if not ending OR if writing it failed


def _result(r, tool: str):
    if r.is_error:
        raise RuntimeError(f"{tool} failed: {r.content}")
    sc = r.structured_content
    return sc["result"] if "result" in sc else sc


def decide(req: EndingInput) -> tuple[int, EndingType | None]:
    """Pure policy: no I/O, so it's trivially testable and can never fail on a network."""
    delta = min(max(req.progress_delta, MIN_DELTA), MAX_DELTA)
    progress = min(req.progress + delta, 100)
    if progress >= 100:
        return progress, "progress_100"
    limit = MAX_TURNS[req.user_tier]
    if limit is not None and req.turn_number >= limit:
        return progress, "turn_limit"
    return progress, None


async def write_ending(req: EndingInput, ending_type: EndingType) -> str:
    async with Client(CHARACTER_TOOLS_URL) as c:
        history = _result(
            await c.call_tool("get_turn_history", {"game_id": str(req.game_id)}),
            "get_turn_history",
        )
    # This turn isn't in the database yet (we run before the commit), so add it ourselves.
    history.append({
        "turn_number": req.turn_number,
        "user_choice": req.user_choice or None,
        "story_segment": req.story_segment,
    })
    async with Client(STORY_TOOLS_URL) as c:
        out = _result(await c.call_tool("generate_ending", {
            "genre": req.genre,
            "ending_type": ending_type,
            "history": history,
            "world_facts": req.world_facts,
            "characters": req.characters,
            "user_tier": req.user_tier,          # from the JWT, for cost attribution
        }), "generate_ending")
    return out["ending_summary"]


async def run_ending(req: EndingInput) -> EndingOutput:
    progress, ending_type = decide(req)
    if ending_type is None:
        return EndingOutput(progress=progress, should_end=False)

    # The DECISION is final. The TEXT is best-effort: a failed epilogue must not fail
    # the player's last turn or let the game continue past its limit.
    try:
        summary = await write_ending(req, ending_type)
    except Exception:
        logger.exception("ending text failed for game %s; ending without summary", req.game_id)
        summary = None
    return EndingOutput(progress=progress, should_end=True, ending_type=ending_type, ending_summary=summary)