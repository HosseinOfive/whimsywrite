"""knowledge_tools — MCP server for lore retrieval (RAG) (port 9002).

Lore is stored in Pinecone, searched with a metadata filter FIRST and ranked
second, so a chunk the caller may not read never becomes a candidate. Two stores
satisfy the LoreStore protocol below: the Pinecone one, and the inert fake the
end-to-end suite uses. The tool contract does not change between them.
"""
import json
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Literal, Protocol
import hashlib

from openai import AsyncOpenAI
from pinecone import DenseVectorQuery
from pinecone import AsyncPinecone
from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel
from fake import FAKE_LLM, FakeLoreStore, fake_lore_plan
from metrics import FAKE_LLM_CALLS, PLANNER_MODEL, record_usage
from prometheus_client import generate_latest, CONTENT_TYPE_LATEST
from starlette.requests import Request
from starlette.responses import Response


EMBED_MODEL = "text-embedding-3-small"  # 1536 dims; must match the index
MIN_SCORE = 0.25  # measured for EMBED_MODEL (scripts/test_search.py); re-measure if the model changes
VECTOR_FIELD = "embedding"              # contract with scripts/create_index.py

# How much of a previous search result the planner is shown. Enough to judge
# whether the topic was covered, bounded so that three rounds of accumulated
# chunks cannot grow the prompt without limit -- the planner is the cheap step
# and must stay cheap. Code decides this, not the model.
CHUNK_PREVIEW_CHARS = 240


Tier = Literal["free", "premium", "admin"]

# Which lore tiers each user tier may read. This is the RBAC rule.
TIER_ACCESS: dict[str, list[str]] = {
    "free": ["free"],
    "premium": ["free", "premium"],
    "admin": ["free", "premium", "admin"],
}


class LoreChunk(BaseModel):
    text: str
    genre: str
    document: str
    tier_required: Tier


class LoreStore(Protocol):
    """What search_lore and upload_lore actually require of a store.

    A Protocol rather than a base class because the two implementations share no
    code -- one talks to Pinecone, one returns nothing -- and because it is the
    only honest way to annotate AppContext now that InMemoryLoreStore is gone.
    The old annotation named a class whose `search` and `add` were SYNCHRONOUS
    while every store actually held there is awaitable, so the field was not
    merely stale, it was wrong in a way a type checker would have rejected.
    """

    async def search(
        self, query: str, genre: str, allowed_tiers: list[str], top_k: int,
        user_tier: str,
    ) -> list[str]: ...

    async def add(self, chunk: LoreChunk) -> None: ...


class PineconeLoreStore:
    """The real store. Embedding is an internal detail of this class."""

    def __init__(self, index, openai_client: AsyncOpenAI):
        self._index = index
        self._openai = openai_client

    async def _embed(self, text: str, tool: str, user_tier: str) -> list[float]:
        response = await self._openai.embeddings.create(model=EMBED_MODEL, input=text)
        record_usage(tool, EMBED_MODEL, response.usage, user_tier)
        return response.data[0].embedding

    async def search(
        self, query: str, genre: str, allowed_tiers: list[str], top_k: int, user_tier: str
    ) -> list[str]:
        vector = await self._embed(query, "search_lore", user_tier)
        response = await self._index.documents.search(
            namespace=genre,
            score_by=[DenseVectorQuery(field=VECTOR_FIELD, values=vector)],
            top_k=top_k,
            include_fields=["text"],
            filter={"tier_required": {"$in": allowed_tiers}},  # RBAC at the vector layer
        )
        return [m.text for m in response.matches if m.score >= MIN_SCORE]

    async def add(self, chunk: LoreChunk) -> None:
        vector = await self._embed(chunk.text, "upload_lore", "unknown")
        digest = hashlib.sha256(chunk.text.encode()).hexdigest()[:16]
        await self._index.documents.upsert(
            namespace=chunk.genre,
            documents=[{
                "_id": f"{chunk.document}-{digest}",
                VECTOR_FIELD: vector,
                "text": chunk.text,
                "document": chunk.document,
                "tier_required": chunk.tier_required,
            }],
        )


@dataclass
class AppContext:
    store: LoreStore
    # None under FAKE_LLM. plan_lore_search checks the flag before it reaches
    # for this, which is what keeps 'the e2e stack needs no OpenAI key' true.
    planner: AsyncOpenAI | None


@asynccontextmanager
async def lifespan(server) -> AsyncIterator[AppContext]:
    # The fake short-circuits before any credential is read, so the end-to-end
    # stack starts with no OpenAI key and no Pinecone index.
    if FAKE_LLM:
        yield AppContext(store=FakeLoreStore(), planner=None)
        return

    openai_client = AsyncOpenAI(api_key=os.environ["OPENAI_API_KEY"])   # fail closed
    pc = AsyncPinecone(api_key=os.environ["PINECONE_API_KEY"])
    try:
        index = await pc.index(host=os.environ["PINECONE_HOST"])  # by host: no lookup call
        async with index:
            # One client for both: the planner and the embedder talk to the same
            # API, and a second would double the connection pool for nothing.
            yield AppContext(
                store=PineconeLoreStore(index, openai_client),
                planner=openai_client,
            )
    finally:
        await pc.close()
        await openai_client.close()

mcp = MCPServer("knowledge-tools", lifespan=lifespan)


@mcp.tool()
async def search_lore(
    query: str,
    genre: str,
    user_tier: Tier,
    ctx: Context[AppContext],
    top_k: int = 5,
) -> list[str]:
    """Search the lore library for passages relevant to the query, within one genre.

    Only returns lore the user's tier is allowed to read.
    """
    store = ctx.request_context.lifespan_context.store
    allowed = TIER_ACCESS[user_tier]
    return await store.search(query, genre, allowed, top_k, user_tier)


# --- plan_lore_search ---
#
# This is the agentic step's LLM call, and until Phase 9 step 2 it lived in
# agents/narrative_director/agent.py: OpenAI called from inside an agent, above
# the layer where the fake and the cost metrics live. That placement is what made
# its spend invisible -- sf2_llm_cost_usd_total could not see it, and the
# end-to-end suite had to blank the agent's API key to stop it buying tokens.
#
# The invariant it restores: EVERY OpenAI call in this system lives in an MCP
# tool server. One layer holds the API key, the fake and the cost metric, so
# "measured" and "fakeable" are properties of where a call is, not of whether
# someone remembered.
#
# What stayed in the agent is the part that is genuinely the agent's: the loop,
# and the decision of WHEN to stop. This tool answers one question per call and
# holds no state between them.

PLANNER_PROMPT = """You are the narrative director of a {genre} interactive story.
The next scene is about to be written. Your only job now is to decide whether the writer
needs MORE lore than it already has.

If the player's choice involves specific places, factions, technology, creatures, or history
that the known lore doesn't cover, set need_more and give one short, specific query covering
ONE topic. If the known lore is enough, or your earlier searches already answered the
question, set need_more to false and leave the query empty.

You have made {rounds_used} of at most {max_rounds} searches."""


class LoreSearchPlan(BaseModel):
    """The planner's entire vocabulary.

    One boolean and one string, and that is deliberately all. The previous design
    exposed search_lore to the model as an OpenAI function, which meant the model
    could attempt to send user_tier, genre, game_id or top_k, and two layers of
    scrubbing existed to strip them (a schema filter, then a second strip of what
    the model actually sent, commented "defense in depth").

    None of that is needed now, because none of it is expressible: the model's
    only channel to the outside is a query string. A filter you no longer need
    beats a filter that works. Tier filtering stays where it always was, in
    search_lore, which the CALLER invokes with a tier the model never sees.
    """

    need_more: bool
    query: str = ""


class PriorSearch(BaseModel):
    """One round the caller has already run, and what it actually returned.

    The chunks themselves, truncated -- not a summary. A summary would be another
    model call to make the cheap step expensive, or a hand-written heuristic
    pretending to be one.
    """

    query: str
    results: list[str] = []


@mcp.tool()
async def plan_lore_search(
    genre: str,
    user_choice: str,
    known_lore: list[str],
    world_facts: list[str],
    characters: list[dict],
    previous: list[PriorSearch],
    ctx: Context[AppContext],
    max_rounds: int = 3,
    user_tier: str = "unknown",
) -> LoreSearchPlan:
    """Decide whether the story writer needs more lore, and if so what to search for.

    Returns one query or a signal to stop. Stateless: the caller owns the loop and
    reports what it has already searched in `previous`.

    user_tier is injected by server code from the JWT for cost attribution only. It
    is used as a metric label and NOWHERE else -- it is not in the prompt, not in
    the messages, and not in the output schema, so a user's tier cannot change what
    the planner is asked or what it answers. Only the search it leads to is
    tier-filtered, inside search_lore.
    """
    if FAKE_LLM:
        FAKE_LLM_CALLS.labels("plan_lore_search").inc()
        return LoreSearchPlan(**fake_lore_plan(len(previous)))

    planner = ctx.request_context.lifespan_context.planner
    if planner is None:  # unreachable: only the fake path yields a None planner
        raise ToolError("plan_lore_search: no planner client")

    history = "\n".join(
        f"Search {i + 1}: {p.query!r} returned "
        + (
            "; ".join(c[:CHUNK_PREVIEW_CHARS] for c in p.results)
            if p.results
            else "nothing"
        )
        for i, p in enumerate(previous)
    )

    completion = await planner.chat.completions.parse(
        model=PLANNER_MODEL,
        messages=[
            {"role": "system", "content": PLANNER_PROMPT.format(
                genre=genre, rounds_used=len(previous), max_rounds=max_rounds)},
            {"role": "user", "content": (
                f"Player's choice: {user_choice or '(opening scene)'}\n"
                f"Known lore: {json.dumps(known_lore)}\n"
                f"Known facts: {json.dumps(world_facts)}\n"
                f"Characters: {json.dumps(characters)}"
                + (f"\n\nAlready searched:\n{history}" if history else "")
            )},
        ],
        response_format=LoreSearchPlan,
    )
    # Recorded through the same helper and labels as every other tool here, so the
    # planner's spend appears in sf2_llm_cost_usd_total exactly as generate_story's
    # does. gpt-4o-mini was already in the price table.
    record_usage("plan_lore_search", PLANNER_MODEL, completion.usage, user_tier)

    message = completion.choices[0].message
    if message.refusal:
        raise ToolError(f"plan_lore_search: model refused: {message.refusal}")
    if message.parsed is None:
        raise ToolError("plan_lore_search: model returned no parseable output")

    plan = message.parsed
    # need_more with no query is treated as done rather than as an empty search:
    # a blank query would embed to noise and cost a real retrieval to learn nothing.
    if not plan.query.strip():
        plan.need_more = False
    return plan


@mcp.tool()
async def upload_lore(
    text: str,
    genre: str,
    document_name: str,
    ctx: Context[AppContext],
    tier_required: Tier = "free",
) -> bool:
    """Add a lore passage to the library. Admin-only: the gateway enforces who may call this."""
    store = ctx.request_context.lifespan_context.store
    await store.add(LoreChunk(text=text, genre=genre, document=document_name, tier_required=tier_required))
    return True

@mcp.custom_route("/metrics", methods=["GET"])
async def metrics(request: Request) -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

if __name__ == "__main__":
    mcp.run(
        transport="streamable-http",
        host=os.getenv("MCP_HOST", "127.0.0.1"),
        port=int(os.getenv("MCP_PORT", "9002")),
    )