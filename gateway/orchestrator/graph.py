import json
import logging
from typing import Any

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel

from gateway.database import get_pool
from gateway.orchestrator.state import StoryState
from gateway.services.ending_client import evaluate_ending
from gateway.services.lore_client import search_lore
from gateway.services.memory_client import update_memory
from gateway.services.story_client import generate_story_turn
from gateway.metrics import STORY_ENDINGS, dependency
from gateway.orchestrator.instrument import instrumented_node

logger = logging.getLogger(__name__)

# the nodes each retruns the changes
@instrumented_node("world_builder")
async def world_builder(state: StoryState) -> dict:
    """Best effort: a turn without a lore is still valid"""
    try:
        async with dependency("world_builder"):
            return {"retrieved_lore": await search_lore(state)}
    except Exception:
        logger.exception("Lore retrieval failed for game %s; continuing without lore", state["game_id"])
        return {"retrieved_lore": []}

@instrumented_node("narrative_director")
async def narrative_director(state: StoryState) -> dict:
    """Essential: AgentError propagates -> 502, nothing committed."""
    async with dependency("narrative_director"):
        return await generate_story_turn(state)  # story_segment, choices, progress_delta

@instrumented_node("ending_evaluator")
async def ending_evaluator(state: StoryState) -> dict:
    """Essential: turn limits are an acess rule; they mist not lapse when a service os dpwn"""
    story = {"story_segment": state["story_segment"],"progress_delta": state["progress_delta"]}
    async with dependency("ending_evaluator"):
        ending = await evaluate_ending(state, story, state["turn_number"])
    return {
        "progress_delta": ending.progress - state["progress"],
        "progress": ending.progress,
        "should_end": ending.should_end,
        "ending_type": ending.ending_type,
        "ending_summary": ending.ending_summary
    }


async def commit(state: StoryState) -> dict:
    """The source of truth: turn + game + agent_state in ONE transaction."""
    pool = get_pool()
    async with pool.acquire() as conn:
        async with conn.transaction():
            turn = await conn.fetchrow(
                """
                INSERT INTO turns
                    (game_id, turn_number, user_choice, story_segment, choices, progress_delta)
                VALUES ($1, $2, $3, $4, $5, $6)
                RETURNING id
                """,
                state["game_id"], state["turn_number"],
                state["user_choice"] or None,             # opening turn stores NULL, not ""
                state["story_segment"],
                json.dumps(state["choices"]),
                state["progress_delta"],
            )
            await conn.execute(
                """
                UPDATE games
                SET progress = $1, status = $2, ending_summary = $3, ending_type = $4, updated_at = NOW()
                WHERE id = $5
                """,
                state["progress"],
                "ended" if state["should_end"] else "active",
                state["ending_summary"],
                state["ending_type"],
                state["game_id"],
            )
            await conn.execute(
                "UPDATE agent_states SET turn_count = $1, updated_at = NOW() WHERE game_id = $2",
                state["turn_number"], state["game_id"],
            )

    # Only here, after the transaction committed: a replayed final turn never
    # reaches the graph, so endings can't be double-counted.
    if state["should_end"]:
        STORY_ENDINGS.labels(state["ending_type"] or "unknown").inc()

    return {"turn_id": str(turn["id"])}


class MemoryResult(BaseModel):
    world_facts: list[str]
    characters: list[dict[str, Any]]


@instrumented_node("character_director")
async def character_director(state: StoryState) -> dict:
    """Best-effort, AFTER commit: a forgetful story beats a corrupt one."""
    try:
        # validate inside, so a malformed payload counts as a dependency failure too
        async with dependency("character_director"):
            data = await update_memory(state, state["story_segment"], state["turn_number"])
            memory = MemoryResult.model_validate(data)
        return {"world_facts": memory.world_facts, "characters": memory.characters}
    except Exception:
        logger.exception("Memory update failed for game %s turn %s", state["game_id"], state["turn_number"])
        return {}


# ---------- Routing ----------

def after_commit(state: StoryState) -> str:
    """No memory work on the final turn: there are no future turns to remember for."""
    return END if state["should_end"] else "character_director"


# ---------- Assembly ----------

def build_story_graph():
    graph = StateGraph(StoryState)

    graph.add_node("world_builder", world_builder)
    graph.add_node("narrative_director", narrative_director)
    graph.add_node("ending_evaluator", ending_evaluator)
    graph.add_node("commit", commit)
    graph.add_node("character_director", character_director)

    graph.add_edge(START, "world_builder")
    graph.add_edge("world_builder", "narrative_director")
    graph.add_edge("narrative_director", "ending_evaluator")
    graph.add_edge("ending_evaluator", "commit")
    graph.add_conditional_edges("commit", after_commit, ["character_director", END])
    graph.add_edge("character_director", END)

    return graph.compile()


# Compiled once at import, reused for every request (same idea as the DB pool).
story_graph = build_story_graph()