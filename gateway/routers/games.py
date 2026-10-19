# gateway/routers/games.py
"""
Game routes. Phase 2: create a game, then play turns through it.
"""
from fastapi import APIRouter, Depends, HTTPException
from typing import Literal 
from gateway.database import get_pool
from gateway.middleware.auth import get_current_user, CurrentUser
from gateway.orchestrator.state import StoryState
from gateway.models.game import GameCreate, TurnSubmit
from gateway.models.game import GameSummary
import json
import logging
from gateway.services.lore_client import search_lore
from gateway.services.memory_client import save_memory
from gateway.services.story_client import extract_memory, generate_story_turn
from gateway.services.ending_client import evaluate_ending 

logger = logging.getLogger(__name__)
router = APIRouter()

# Spec Section 5: concurrent ACTIVE games allowed per tier.
# admin is effectively unlimited; we use a large sentinel rather than
# special-casing None everywhere.
CONCURRENT_GAME_LIMIT = {"free": 1, "premium": 5, "admin": 9999}


@router.post("/new")
async def create_game(
    payload: GameCreate,
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    Create a new story session for the logged-in user.
    Enforces the per-tier concurrent active-game limit, then creates
    BOTH the game row and its companion agent_states row in one transaction.
    """
    pool = get_pool()

    async with pool.acquire() as conn:
        # --- Enforce concurrent-game limit ---
        limit = CONCURRENT_GAME_LIMIT.get(current_user.tier, 1)
        active_count = await conn.fetchval(
            "SELECT COUNT(*) FROM games WHERE user_id = $1 AND status = 'active'",
            current_user.id,
        )
        if active_count >= limit:
            raise HTTPException(
                status_code=403,
                detail=f"Your tier ({current_user.tier}) allows {limit} active game(s). "
                       f"Finish or end one before starting another.",
            )

        # --- Validate the genre exists ---
        genre = await conn.fetchrow(
            "SELECT id, name FROM genres WHERE id = $1", payload.genre_id
        )
        if not genre:
            raise HTTPException(status_code=404, detail="Genre not found.")

        # --- Create game + agent_states together, atomically ---
        # If the second insert fails, the transaction rolls back the first.
        # We never want a game with no agent_state to load on turn 1.
        async with conn.transaction():
            game = await conn.fetchrow(
                """
                INSERT INTO games (user_id, genre_id, title)
                VALUES ($1, $2, $3)
                RETURNING id, title, progress, status
                """,
                current_user.id, payload.genre_id, payload.title,
            )
            await conn.execute(
                "INSERT INTO agent_states (game_id) VALUES ($1)",
                game["id"],
            )

    return {
        "game_id": str(game["id"]),
        "title": game["title"],
        "genre": genre["name"],
        "progress": game["progress"],
        "status": game["status"],
    }

@router.get("", response_model=list[GameSummary])
async def list_games(
    status: Literal["active", "ended"] | None = None,
    current_user: CurrentUser = Depends(get_current_user),
):
    """List the current user's games, newest first. Optional ?status= filter."""
    query = """
        SELECT g.id, g.title, gen.name AS genre, g.progress, g.status, g.created_at
        FROM games g
        JOIN genres gen ON gen.id = g.genre_id
        WHERE g.user_id = $1
          AND ($2::text IS NULL OR g.status = $2)
        ORDER BY g.created_at DESC
    """
    async with get_pool().acquire() as conn:
        rows = await conn.fetch(query, current_user.id, status)

    return [{**dict(row), "id": str(row["id"])} for row in rows]


@router.post("/{game_id}/turn")
async def submit_turn(
    game_id: str,
    payload: TurnSubmit,
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    The core loop. Load state -> generate next beat -> persist -> return.
    """
    pool = get_pool()

    async with pool.acquire() as conn:
        # --- Load game, verify ownership + active status, get genre name ---
        game = await conn.fetchrow(
            """
            SELECT g.id, g.progress, g.status, ge.name AS genre_name
            FROM games g
            JOIN genres ge ON ge.id = g.genre_id
            WHERE g.id = $1 AND g.user_id = $2
            """,
            game_id, current_user.id,
        )
        if not game:
            # Either the game doesn't exist OR it isn't this user's.
            # We return the same 404 for both -- never reveal that a game
            # exists but belongs to someone else (same anti-enumeration
            # instinct as the login route).
            raise HTTPException(status_code=404, detail="Game not found.")
        if game["status"] == "ended":
            raise HTTPException(status_code=400, detail="This story has already ended.")

        # --- Load the companion agent_state ---
        agent_state = await conn.fetchrow(
            "SELECT world_facts, characters, turn_count FROM agent_states WHERE game_id = $1",
            game_id,
        )

        # --- Assemble the StoryState the engine expects ---
        # asyncpg returns JSONB columns as strings; parse them into Python.
        import json
        state: StoryState = {
            "user_choice": payload.choice,
            "genre": game["genre_name"],
            "user_tier": current_user.tier,
            "game_id": game_id,
            "world_facts": json.loads(agent_state["world_facts"]),
            "characters": json.loads(agent_state["characters"]),
            "turn_count": agent_state["turn_count"],
            "progress": game["progress"],
            "retrieved_lore": [],
            "story_segment": "",
            "choices": [],
            "progress_delta": 0,
            "should_end": False,
            "ending_summary": None,
        }

    # --- Generate the next beat (outside the connection; it's a slow network
    #     call and we don't want to hold a DB connection while we wait) ---
    # --- Retrieve lore: enriches the story, but the story doesn't require it ---
    # If knowledge_tools is down, retrieved_lore stays [] and the turn proceeds
    # exactly as it did before RAG existed.
    try:
        state["retrieved_lore"] = await search_lore(state)
    except Exception:
        logger.exception("Lore retrieval failed for game %s; continuing without lore", game_id)
    result = await generate_story_turn(state)

    new_turn_number = state["turn_count"] + 1

    # --- Ending decision: owned by the Ending Evaluator agent ---
    # ESSENTIAL: if it fails, AgentError -> 502 and nothing is written. A turn limit
    # is an access rule; it must not silently lapse when a service is down.
    # Runs BEFORE the transaction so should_end + ending_summary commit with the turn.
    ending = await evaluate_ending(state, result, new_turn_number)

    # Store the delta actually applied (after clamping), not the model's raw number,
    # so turns.progress_delta always adds up to games.progress.
    applied_delta = ending.progress - state["progress"]

    # --- Persist everything atomically ---
    async with pool.acquire() as conn:
        async with conn.transaction():
            turn = await conn.fetchrow(
                """
                INSERT INTO turns
                    (game_id, turn_number, user_choice, story_segment, choices, progress_delta)
                VALUES ($1, $2, $3, $4, $5, $6)
                RETURNING id
                """,
                game_id, new_turn_number,
                payload.choice or None,           # opening turn stores NULL, not ""
                result["story_segment"],
                json.dumps(result["choices"]),    # list -> JSONB
                applied_delta,
            )
            await conn.execute(
                """
                UPDATE games
                SET progress = $1, status = $2, ending_summary = $3, updated_at = NOW()
                WHERE id = $4
                """,
                ending.progress,
                "ended" if ending.should_end else "active",
                ending.ending_summary,
                game_id,
            )
            await conn.execute(
                "UPDATE agent_states SET turn_count = $1, updated_at = NOW() WHERE game_id = $2",
                new_turn_number, game_id,
            )

    # --- Update story memory: best-effort, AFTER the turn is safely committed ---
    # Skipped on the final turn: there are no future turns to remember for.
    if not ending.should_end:
        try:
            memory = await extract_memory(state, result["story_segment"], new_turn_number)
            await save_memory(game_id, memory["new_facts"], memory["characters"])
        except Exception:
            logger.exception(
                "Memory update failed for game %s turn %s", game_id, new_turn_number
            )

    return {
        "turn_id": str(turn["id"]),
        "story_segment": result["story_segment"],
        # The story is over: no choices to offer. (They're still stored on the turn row.)
        "choices": [] if ending.should_end else result["choices"],
        "progress": ending.progress,
        "should_end": ending.should_end,
        "ending_type": ending.ending_type,
        "ending_summary": ending.ending_summary,
    }