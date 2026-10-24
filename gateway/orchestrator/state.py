# gateway/orchestrator/state.py
"""
The shared state object for a single story turn.

In Phase 2 this is just the input/output of our one story function.
In Phase 4 this SAME TypedDict becomes the state LangGraph threads
between the four A2A agents -- so the field names here are the contract
for the entire pipeline later. Define once, reuse everywhere.
"""
from typing import TypedDict, Optional


class StoryState(TypedDict):
    # --- Input (set when the turn starts) ---
    user_choice: str          # what the user picked this turn ("" on the opening turn)
    genre: str                # genre name, e.g. "cyberpunk"
    user_tier: str            # "free" | "premium" | "admin"
    game_id: str              # UUID of the current game

    # --- World state (loaded from Postgres at turn start) ---
    world_facts: list[str]    # established lore facts
    characters: list[dict]    # active characters
    turn_count: int           # which turn number this is
    progress: int             # 0..100

    # --- RAG results (World Builder fills this in Phase 5; empty for now) ---
    retrieved_lore: list[str]

    # --- Story output (the story function fills these) ---
    story_segment: str        # generated story text
    choices: list[str]        # exactly 3 choices for the next turn
    progress_delta: int       # how much this turn advanced progress

    # --- Ending (Ending Evaluator fills this in Phase 4; defaults for now) ---
    should_end: bool
    ending_summary: Optional[str]


    turn_number: int               # the number of the turn being produced (turn_count + 1)
    turn_id: Optional[str]         # set by the commit node
    ending_type: Optional[str]     # "progress_100" | "turn_limit" | None