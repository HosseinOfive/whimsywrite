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

from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from pydantic import BaseModel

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

    def search(self, query: str, genre: str, allowed_tiers: list[str], top_k: int) -> list[str]:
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
async def lifespan(server: MCPServer) -> AsyncIterator[AppContext]:
    store = InMemoryLoreStore()
    for chunk in SEED_LORE:
        store.add(chunk)
    yield AppContext(store=store)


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
    return store.search(query, genre, allowed, top_k)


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
    store.add(LoreChunk(text=text, genre=genre, document=document_name, tier_required=tier_required))
    return True


if __name__ == "__main__":
    mcp.run(
        transport="streamable-http",
        host=os.getenv("MCP_HOST", "127.0.0.1"),
        port=int(os.getenv("MCP_PORT", "9002")),
    )