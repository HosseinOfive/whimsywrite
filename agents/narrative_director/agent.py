import json
import logging
import os
from typing import Any, Literal

from mcp import Client
from pydantic import BaseModel, Field

STORY_TOOLS_URL = os.getenv("STORY_TOOLS_URL", "http://127.0.0.1:9001/mcp")
KNOWLEDGE_TOOLS_URL = os.getenv("KNOWLEDGE_TOOLS_URL", "http://127.0.0.1:9002/mcp")

MAX_ROUNDS = 3                  # hard cap: an LLM in a loop must not be able to loop forever
MODEL_TOP_K = 2                 # chunks per planner-initiated search (code decides cost, not the model)
CHUNK_PREVIEW_CHARS = 240       # mirrors knowledge_tools' constant: bound the planner's prompt growth

# This agent makes NO OpenAI calls. The planning model is reached through
# knowledge-tools' plan_lore_search, so the key, the cost metric and the fake all
# live at the MCP layer -- see that tool's comment for why that invariant matters.
# Nothing here should ever import `openai` again.

logger = logging.getLogger("narrative_director")

Tier = Literal["free", "premium", "admin"]


class NarrativeInput(BaseModel):
    genre: str
    user_tier: Tier                             # trusted: from the JWT via the gateway
    user_choice: str = ""
    progress: int = Field(ge=0, le=100)
    world_facts: list[str] = []
    characters: list[dict[str, Any]] = []
    retrieved_lore: list[str] = []              # the World Builder's baseline lore


class NarrativeOutput(BaseModel):
    story_segment: str
    choices: list[str]
    progress_delta: int


# ---------- The agentic loop: the agent decides WHEN, a tool decides WHAT ----------
#
# Until Phase 9 step 2 this was an OpenAI tool-calling conversation held here,
# with search_lore exposed to the model as a function. That meant this agent
# called OpenAI directly -- above the MCP layer, so its spend was invisible to
# sf2_llm_cost_usd_total and unreachable by FAKE_LLM.
#
# It also meant the model could ATTEMPT to send user_tier, genre, game_id or
# top_k, so two layers of scrubbing existed to strip them: a schema filter
# (to_openai_tool) and a second strip of whatever the model actually sent,
# commented "defense in depth". Both are gone, and nothing replaced them,
# because the planner's only output is now a query string: there is no channel
# through which a tier could be expressed. A filter you no longer need beats a
# filter that works.
#
# What stayed here is what is genuinely the agent's reasoning: the loop, the
# round cap, and the fact that planning is best-effort.


def _truncate(chunks: list[str]) -> list[str]:
    """Code, not the model, decides how much context one round may carry."""
    return [c[:CHUNK_PREVIEW_CHARS] for c in chunks]


async def search_once(kc: Client, query: str, req: NarrativeInput) -> list[str]:
    """One retrieval. genre, user_tier and top_k are set HERE, by code, from the
    JWT-derived request -- the planner never sees them and cannot supply them."""
    logger.info("planner -> search_lore query=%r tier=%s", query, req.user_tier)
    result = await kc.call_tool("search_lore", {
        "query": query,
        "genre": req.genre,
        "user_tier": req.user_tier,
        "top_k": MODEL_TOP_K,
    })
    if result.is_error:
        raise RuntimeError(f"search_lore failed: {result.content}")
    return result.structured_content["result"]


async def gather_lore(req: NarrativeInput) -> list[str]:
    """The agentic part: the MODEL decides whether and what to search, one round at
    a time, through plan_lore_search. Returns only NEW chunks."""
    extra: list[str] = []
    previous: list[dict] = []

    async with Client(KNOWLEDGE_TOOLS_URL) as kc:
        for _ in range(MAX_ROUNDS):
            plan = await kc.call_tool("plan_lore_search", {
                "genre": req.genre,
                "user_choice": req.user_choice,
                "known_lore": req.retrieved_lore + extra,
                "world_facts": req.world_facts,
                "characters": req.characters,
                "previous": previous,
                "max_rounds": MAX_ROUNDS,
                "user_tier": req.user_tier,   # cost attribution only; see the tool
            })
            if plan.is_error:
                raise RuntimeError(f"plan_lore_search failed: {plan.content}")

            decision = plan.structured_content
            if not decision["need_more"]:
                break   # the planner decided the writer has enough

            query = decision["query"]
            found = await search_once(kc, query, req)
            # What the planner is told next round is what the search really
            # returned, truncated -- not a summary of it.
            previous.append({"query": query, "results": _truncate(found)})
            for c in found:
                if c not in req.retrieved_lore and c not in extra:
                    extra.append(c)

    return extra


# ---------- The agent ----------

async def run_narrative(req: NarrativeInput) -> NarrativeOutput:
    lore = list(req.retrieved_lore)

    # The agentic step is best-effort INSIDE an essential agent: if planning fails,
    # write the scene exactly as before, with the baseline lore.
    try:
        extra = await gather_lore(req)
        lore += extra
        logger.info("planner added %d new lore chunk(s)", len(extra))
    except Exception as exc:
        # Best-effort INSIDE an essential agent: the scene still gets written with
        # the baseline lore. WARNING with the exception TYPE, because the causes
        # are operationally different -- knowledge-tools being down, the planner
        # model refusing, a Pinecone timeout -- and "lore planning failed" alone
        # cannot be triaged from a log line.
        logger.warning(
            "lore planning failed (%s); continuing with baseline lore",
            type(exc).__name__, exc_info=True,
        )

    async with Client(STORY_TOOLS_URL) as client:
        result = await client.call_tool("generate_story", {
            **req.model_dump(exclude={"user_tier", "retrieved_lore"}),
            "retrieved_lore": lore,
            # Re-added explicitly, AFTER the exclude, so it is visibly code-set:
            # the planner model never sees or supplies this.
            "user_tier": req.user_tier,
        })
    if result.is_error:
        raise RuntimeError(f"generate_story failed: {result.content}")
    return NarrativeOutput.model_validate(result.structured_content)