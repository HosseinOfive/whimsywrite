"""story_tools — MCP server for story generation (port 9001)."""
import json
import os
from pathlib import Path
from typing import Literal
from dotenv import load_dotenv
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from openai import AsyncOpenAI
from pydantic import BaseModel
from fake import FAKE_LLM, fake_ending, fake_memory, fake_story
from metrics import FAKE_LLM_CALLS, PROGRESS_CLAMPED, record_usage
from prometheus_client import generate_latest, CONTENT_TYPE_LATEST
from starlette.requests import Request
from starlette.responses import Response
# Walk up from this file looking for a .env (local dev). In Docker there is
# none: compose injects the variables, so this finds nothing and does nothing.
_env_file = next(
    (p / ".env" for p in Path(__file__).resolve().parents if (p / ".env").exists()),
    None,
)
if _env_file:
    load_dotenv(_env_file)

# --- Story constants: a DELIBERATE deviation from spec section 6, not a
# leftover from testing. These are the shipped values; the spec's are not.
#
# The spec asks for 150-200-word segments, a progress delta of 5-15, and a
# 300-400-word ending. Each conflicts with how the story is actually read:
#
#   Length. StreamingText reveals at 60 chars/s (DESIGN.md section 8), which is
#   what makes a segment that arrives whole read as a stream. A 150-200-word
#   segment is ~1000 chars, so it takes about 17 SECONDS to finish appearing,
#   and a 300-400-word ending about 35. At 60-90 words a beat lands in ~7s,
#   which is a pause, not a wait. Raising the reveal rate instead would undo the
#   effect the paced reveal exists to create.
#
#   Delta. At 5-15 the expected climb is 10 per turn, so a free player's
#   10-turn story reaches ~100 only in the best case and almost always ends on
#   `turn_limit` instead -- the weaker of the two endings, and the one that
#   reads as running out of road rather than arriving. 12-25 makes progress_100
#   the normal outcome and the turn limit the exception.
#
# Changing these is a product decision about pacing, not a cleanup task. The
# bounds are also duplicated in agents/ending_evaluator/agent.py, deliberately:
# that is the independent check at a service boundary. Change both or neither.
SEGMENT_WORDS = "60-90 words"      # spec section 6 says 150-200; see above
PROGRESS_MIN = 12                  # spec section 6 says 5; see above
PROGRESS_MAX = 25                  # spec section 6 says 15; see above
STORY_MODEL = "gpt-4o"
CHEAP_MODEL = "gpt-4o-mini"
mcp = MCPServer("story-tools")

# One client per process, created once and reused.
# Reads OPENAI_API_KEY from the environment; fails loudly at startup if missing.
# Under FAKE_LLM there is no key to find and no call to make, so it is never
# constructed: the end-to-end stack must come up without any OpenAI credential.
client = None if FAKE_LLM else AsyncOpenAI()


# --- Contracts. With structured outputs these models ARE the response schema
# sent to OpenAI, so the model cannot return a different shape. ---

class StoryOutput(BaseModel):
    """The contract for one generated story beat."""
    story_segment: str
    choices: list[str]
    progress_delta: int


class Character(BaseModel):
    name: str
    personality: str
    relationship: str
    last_seen_turn: int


class MemoryUpdate(BaseModel):
    """What one story segment changed about the world and its cast."""
    new_facts: list[str]
    characters: list[Character]


def take_parsed(completion, tool: str):
    """Return the schema-validated result, or raise ToolError for expected model failures.

    A schema can't prevent a refusal, so that stays an explicit, reported failure
    (ToolError = message reaches the caller) rather than a crash.
    """
    message = completion.choices[0].message
    if message.refusal:
        raise ToolError(f"{tool}: model refused: {message.refusal}")
    if message.parsed is None:
        raise ToolError(f"{tool}: model returned no parseable output")
    return message.parsed


# --- generate_story ---

def _build_system_prompt(
    genre: str,
    world_facts: list[str],
    characters: list[dict],
    retrieved_lore: list[str],
) -> str:
    facts = "\n".join(world_facts) or "(none established yet)"
    chars = characters or "(none established yet)"
    lore = "\n".join(retrieved_lore) or "(no lore retrieval yet)"

    return f"""You are a master storyteller for a {genre} interactive story.

Established world facts:
{facts}

Active characters:
{chars}

Relevant lore retrieved:
{lore}

Rules:
- story_segment: {SEGMENT_WORDS} continuing the story.
- Never contradict established world facts.
- choices: exactly 3 short, distinct options for what the player does next.
- progress_delta: an integer between {PROGRESS_MIN} and {PROGRESS_MAX} for how far this beat moves the story toward its end."""


def clamp_progress_delta(delta: int) -> int:
    """Hold the model to the range the prompt asked for.

    Structured outputs guarantee progress_delta is an int, not that it is
    sensible. Observed in practice: gpt-4o returned 0 on a turn with no
    retrieved lore, which would stall the story permanently because
    progress_100 then becomes unreachable and only turn_limit can ever fire.
    """
    if delta < PROGRESS_MIN:
        PROGRESS_CLAMPED.labels("low").inc()
        return PROGRESS_MIN
    if delta > PROGRESS_MAX:
        PROGRESS_CLAMPED.labels("high").inc()
        return PROGRESS_MAX
    return delta


@mcp.tool()
async def generate_story(
    genre: str,
    user_choice: str,
    progress: int,
    world_facts: list[str],
    characters: list[dict],
    retrieved_lore: list[str],
    user_tier: str = "unknown",
) -> StoryOutput:
    """Generate the next story segment and 3 choices for the player.

    Pass an empty user_choice for the opening scene. Uses established
    world facts, characters, and retrieved lore to stay consistent.

    user_tier is injected by server code from the JWT for cost attribution only;
    it never reaches the model and the model can never set it.
    """
    if FAKE_LLM:
        FAKE_LLM_CALLS.labels("generate_story").inc()
        return StoryOutput(**fake_story(user_choice, progress, PROGRESS_MAX))

    if user_choice:
        user_msg = (
            f"The user chose: {user_choice}. "
            f"Current progress: {progress}/100. Continue the story."
        )
    else:
        user_msg = "Write the OPENING scene of the story. Progress is 0/100."

    completion = await client.chat.completions.parse(
        model="gpt-4o",
        messages=[
            {"role": "system", "content": _build_system_prompt(
                genre, world_facts, characters, retrieved_lore)},
            {"role": "user", "content": user_msg},
        ],
        response_format=StoryOutput,
    )
    record_usage("generate_story", "gpt-4o", completion.usage, user_tier)
    story = take_parsed(completion, "generate_story")
    story.progress_delta = clamp_progress_delta(story.progress_delta)
    return story


# --- extract_memory ---

EXTRACTION_PROMPT = """You maintain the long-term memory of an interactive {genre} story.

Read the latest story segment and report what changed.

new_facts rules:
- 0 to 3 short, durable facts NEW in this segment (not already in the existing facts).
- Include lasting consequences of the player's choice (e.g. "The player stole MegaCorp's access key").
- Skip momentary details (weather this second, a passing sound) unless they matter later.

characters rules:
- Return the FULL updated cast: every existing character plus any new NAMED character.
- For characters who appear in this segment, set last_seen_turn to {turn_number} and update
  relationship/personality if the segment changed them.
- Characters who don't appear stay exactly as they were.
- "relationship" is how they relate to the player (e.g. "wary ally", "hostile", "unknown")."""


@mcp.tool()
async def extract_memory(
    genre: str,
    story_segment: str,
    user_choice: str,
    turn_number: int,
    existing_facts: list[str],
    characters: list[Character],
    user_tier: str = "unknown",
) -> MemoryUpdate:
    """Read a new story segment and extract new world facts and the updated character cast.

    Uses a small, cheap model: this is analysis, not creative writing.

    user_tier is injected by server code from the JWT for cost attribution only;
    it never reaches the model and the model can never set it.
    """
    if FAKE_LLM:
        FAKE_LLM_CALLS.labels("extract_memory").inc()
        return MemoryUpdate(**fake_memory(turn_number))

    existing_cast = [c.model_dump() for c in characters]
    user_msg = (
        f"Existing facts: {json.dumps(existing_facts)}\n"
        f"Existing characters: {json.dumps(existing_cast)}\n"
        f"Player's choice: {user_choice or '(opening scene)'}\n"
        f"New story segment (turn {turn_number}):\n{story_segment}"
    )

    completion = await client.chat.completions.parse(
        model="gpt-4o-mini",
        temperature=0.2,
        messages=[
            {"role": "system", "content": EXTRACTION_PROMPT.format(
                genre=genre, turn_number=turn_number)},
            {"role": "user", "content": user_msg},
        ],
        response_format=MemoryUpdate,
    )
    record_usage("extract_memory", "gpt-4o-mini", completion.usage, user_tier)
    return take_parsed(completion, "extract_memory")

# --- generate_ending ---

# Spec section 6 says 300-400 words; at 60 chars/s that is ~35s of reveal for
# the one passage a reader most wants to take in at their own pace. Deliberate,
# like SEGMENT_WORDS above.
ENDING_WORDS = "120-180 words"


class TurnRecord(BaseModel):
    turn_number: int
    user_choice: str | None = None
    story_segment: str


class EndingOutput(BaseModel):
    ending_summary: str


ENDING_GUIDANCE = {
    "progress_100": (
        "The story has reached its natural climax. Resolve the central conflict decisively."
    ),
    "turn_limit": (
        "The story must end now even though its arc is unfinished. Bring it to a satisfying "
        "close from where it stands. Do not invent a sudden, unrelated resolution."
    ),
}


@mcp.tool()
async def generate_ending(
    genre: str,
    ending_type: Literal["progress_100", "turn_limit"],
    history: list[TurnRecord],
    world_facts: list[str],
    characters: list[Character],
    user_tier: str = "unknown",
) -> EndingOutput:
    """Write the final scene and a short reflection on the whole story.

    ending_type explains WHY it ends: a natural climax, or a turn limit.
    history must include every turn, including the final one.

    user_tier is injected by server code from the JWT for cost attribution only;
    it never reaches the model and the model can never set it.
    """
    if not history:
        raise ToolError("generate_ending: history is empty")

    if FAKE_LLM:
        FAKE_LLM_CALLS.labels("generate_ending").inc()
        return EndingOutput(**fake_ending(ending_type))

    story_so_far = "\n\n".join(
        f"Turn {t.turn_number}"
        + (f" (player chose: {t.user_choice})" if t.user_choice else " (opening)")
        + f":\n{t.story_segment}"
        for t in history
    )
    system = f"""You are concluding a {genre} interactive story.
{ENDING_GUIDANCE[ending_type]}

ending_summary: {ENDING_WORDS}. Write the final scene, then a brief reflection on the journey
that names the player's key choices and their consequences.
Stay consistent with the established facts and characters."""

    user_msg = (
        f"World facts: {json.dumps(world_facts)}\n"
        f"Characters: {json.dumps([c.model_dump() for c in characters])}\n\n"
        f"The story so far:\n{story_so_far}"
    )

    completion = await client.chat.completions.parse(
        model="gpt-4o",
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user_msg},
        ],
        response_format=EndingOutput,
    )
    record_usage("generate_ending", "gpt-4o", completion.usage, user_tier)
    return take_parsed(completion, "generate_ending")


@mcp.custom_route("/metrics", methods=["GET"])
async def metrics(request: Request) -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)



if __name__ == "__main__":
    mcp.run(
        transport="streamable-http",
        host=os.getenv("MCP_HOST", "127.0.0.1"),
        port=int(os.getenv("MCP_PORT", "9001")),
    )