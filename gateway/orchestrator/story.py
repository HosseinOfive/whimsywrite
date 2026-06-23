# gateway/orchestrator/story.py
"""
The Phase 2 story engine: one function, one OpenAI call, no DB, no FastAPI.

This function is PURE on purpose: StoryState in -> story output dict out.
It never touches the database or the request object. That's what lets it
lift cleanly into the Narrative Director A2A service in Phase 4 -- it has
no entanglements to unpick.
"""
import json

from openai import AsyncOpenAI

from gateway.config import settings
from gateway.orchestrator.state import StoryState

# --- Tunable constants (loosened for testing; spec values in comments) ---
SEGMENT_WORDS = "60-90 words"      # spec: "150-200 words"
PROGRESS_MIN = 12                  # spec: 5
PROGRESS_MAX = 25                  # spec: 5-15
# Why constants up here: the prompt below reads them by name. To switch to
# spec behavior you change two numbers in ONE place, not hunt through prose.

# One client for the whole module -- created ONCE, reused every turn.
# Same reasoning as your asyncpg pool: AsyncOpenAI holds an HTTP connection
# pool internally; making a fresh one per turn throws that pool away.
client = AsyncOpenAI(api_key=settings.OPENAI_API_KEY)


def _build_system_prompt(state: StoryState) -> str:
    """
    Assemble the instructions from current story state.

    world_facts and characters are EMPTY in Phase 2 (no agents fill them yet),
    so early prompts are thin -- that's expected. The structure is what matters:
    when Phase 4/5 populate these fields, this same code gets richer for free.
    """
    facts = "\n".join(state["world_facts"]) or "(none established yet)"
    chars = state["characters"] or "(none established yet)"
    lore = "\n".join(state["retrieved_lore"]) or "(no lore retrieval yet)"

    return f"""You are a master storyteller for a {state['genre']} interactive story.

Established world facts:
{facts}

Active characters:
{chars}

Relevant lore retrieved:
{lore}

Rules:
- Write {SEGMENT_WORDS} for the story segment.
- Never contradict established world facts.
- End with exactly 3 short, distinct choices for the user.
- Assign progress_delta between {PROGRESS_MIN} and {PROGRESS_MAX}.
- Respond ONLY with valid JSON in this exact schema, no markdown:
  {{"story_segment": "...", "choices": ["...", "...", "..."], "progress_delta": 10}}"""


async def generate_story_turn(state: StoryState) -> dict:
    """
    Ask GPT-4o for the next story beat.
    Returns: {"story_segment": str, "choices": list[str], "progress_delta": int}
    """
    # The opening turn has no prior choice; later turns carry the user's pick.
    if state["user_choice"]:
        user_msg = (
            f"The user chose: {state['user_choice']}. "
            f"Current progress: {state['progress']}/100. Continue the story."
        )
    else:
        user_msg = "Write the OPENING scene of the story. Progress is 0/100."

    response = await client.chat.completions.create(
        model="gpt-4o",
        messages=[
            {"role": "system", "content": _build_system_prompt(state)},
            {"role": "user", "content": user_msg},
        ],
        response_format={"type": "json_object"},
    )

    # content is a JSON *string* -- the spec's bug is treating it as a dict.
    # json.loads is the fix you already proved in the smoke test.
    raw = response.choices[0].message.content
    parsed = json.loads(raw)

    return {
        "story_segment": parsed["story_segment"],
        "choices": parsed["choices"],
        "progress_delta": parsed["progress_delta"],
    }