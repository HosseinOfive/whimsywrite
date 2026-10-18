"""story_tools — MCP server for story generation (port 9001)."""
import json
import os
from pathlib import Path

from dotenv import load_dotenv
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from openai import AsyncOpenAI
from pydantic import BaseModel

# Walk up from this file looking for a .env (local dev). In Docker there is
# none: compose injects the variables, so this finds nothing and does nothing.
_env_file = next(
    (p / ".env" for p in Path(__file__).resolve().parents if (p / ".env").exists()),
    None,
)
if _env_file:
    load_dotenv(_env_file)

# --- Tunable constants (loosened for testing; spec values in comments) ---
SEGMENT_WORDS = "60-90 words"      # spec: "150-200 words"
PROGRESS_MIN = 12                  # spec: 5
PROGRESS_MAX = 25                  # spec: 15

mcp = MCPServer("story-tools")

# One client per process, created once and reused.
# Reads OPENAI_API_KEY from the environment; fails loudly at startup if missing.
client = AsyncOpenAI()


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


@mcp.tool()
async def generate_story(
    genre: str,
    user_choice: str,
    progress: int,
    world_facts: list[str],
    characters: list[dict],
    retrieved_lore: list[str],
) -> StoryOutput:
    """Generate the next story segment and 3 choices for the player.

    Pass an empty user_choice for the opening scene. Uses established
    world facts, characters, and retrieved lore to stay consistent.
    """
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
    return take_parsed(completion, "generate_story")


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
) -> MemoryUpdate:
    """Read a new story segment and extract new world facts and the updated character cast.

    Uses a small, cheap model: this is analysis, not creative writing.
    """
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
    return take_parsed(completion, "extract_memory")


# --- check_ending ---

@mcp.tool()
def check_ending(progress: int, turn_count: int, max_turns: int) -> bool:
    """Decide whether the story should end.

    Returns True when progress reaches 100 or the turn limit for the
    user's tier has been hit.
    """
    return progress >= 100 or turn_count >= max_turns


if __name__ == "__main__":
    mcp.run(
        transport="streamable-http",
        host=os.getenv("MCP_HOST", "127.0.0.1"),
        port=int(os.getenv("MCP_PORT", "9001")),
    )