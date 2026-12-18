"""knowledge_tools — MCP server for lore retrieval (RAG) (port 9002).

Phase 3: backed by an in-memory stub that mimics Pinecone's semantics
(metadata filter FIRST, then rank). Phase 5 swaps InMemoryLoreStore for a
Pinecone-backed store; the tool contract below does not change.
"""
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Literal
import hashlib

from openai import AsyncOpenAI
from pinecone import DenseVectorQuery
from pinecone import AsyncPinecone
from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from pydantic import BaseModel
from fake import FAKE_LLM, FakeLoreStore
from metrics import record_usage
from prometheus_client import generate_latest, CONTENT_TYPE_LATEST
from starlette.requests import Request
from starlette.responses import Response


EMBED_MODEL = "text-embedding-3-small"  # 1536 dims; must match the index
MIN_SCORE = 0.25  # measured for EMBED_MODEL (scripts/test_search.py); re-measure if the model changes
VECTOR_FIELD = "embedding"              # contract with scripts/create_index.py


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


class InMemoryLoreStore:
    """Stand-in for Pinecone. Same contract: filter by metadata, then rank."""

    def __init__(self) -> None:
        self._chunks: list[LoreChunk] = []

    def add(self, chunk: LoreChunk) -> None:
        self._chunks.append(chunk)

    def search(
        self, query: str, genre: str, allowed_tiers: list[str], top_k: int,
        user_tier: str = "unknown",
    ) -> list[str]:
        # 1. FILTER: chunks the caller isn't allowed to see never become candidates.
        candidates = [
            c for c in self._chunks
            if c.genre == genre and c.tier_required in allowed_tiers
        ]
        # 2. RANK: naive keyword overlap. Phase 5 replaces this with vector similarity.
        words = set(query.lower().split())
        ranked = sorted(
            candidates,
            key=lambda c: len(words & set(c.text.lower().split())),
            reverse=True,
        )
        return [c.text for c in ranked[:top_k]]


class PineconeLoreStore:
    """Same interface as InMemoryLoreStore. Embedding is an internal detail."""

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

SEED_LORE = [
    LoreChunk(genre="cyberpunk", document="corporations", tier_required="free",
              text="MegaCorp controls most of Neo-Tokyo's power grid and polices its own districts."),
    LoreChunk(genre="cyberpunk", document="technology", tier_required="free",
              text="Neural interfaces let netrunners jack into the city's undernet, at the risk of brain burn."),
    LoreChunk(genre="horror", document="entities", tier_required="premium",
              text="The Hollow Ones wear the faces of the recently dead and cannot cross salt."),
]


@dataclass
class AppContext:
    store: InMemoryLoreStore


@asynccontextmanager
async def lifespan(server) -> AsyncIterator[AppContext]:
    # The fake short-circuits before any credential is read, so the end-to-end
    # stack starts with no OpenAI key and no Pinecone index.
    if FAKE_LLM:
        yield AppContext(store=FakeLoreStore())
        return

    openai_client = AsyncOpenAI(api_key=os.environ["OPENAI_API_KEY"])   # fail closed
    pc = AsyncPinecone(api_key=os.environ["PINECONE_API_KEY"])
    try:
        index = await pc.index(host=os.environ["PINECONE_HOST"])  # by host: no lookup call
        async with index:
            yield AppContext(store=PineconeLoreStore(index, openai_client))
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