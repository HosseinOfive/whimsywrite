"""A lore store that holds nothing, for the default end-to-end run.

Returning no lore is the honest fake here. The retrieval path above this point
is still exercised in full -- world_builder still calls search_lore over MCP,
the gateway still waits for it, the stage note still fires -- but no embedding
is bought and no Pinecone index is touched. story-tools already handles an
empty result; its prompt says "(no lore retrieval yet)" for exactly this case,
so the rest of the system sees a state it is built to see, not a special one.

It also means the end-to-end stack needs no OPENAI_API_KEY and no Pinecone
credentials at all, which is what makes the suite runnable on a fresh clone.
"""
import os

APP_ENV = os.getenv("APP_ENV", "development")
FAKE_LLM = os.getenv("FAKE_LLM") == "1"

if FAKE_LLM and APP_ENV == "production":
    raise RuntimeError(
        "FAKE_LLM is set with APP_ENV=production. The fake exists for the "
        "end-to-end suite; refusing to start."
    )


class FakeLoreStore:
    """Same two methods the real store exposes, both inert."""

    async def search(self, query, genre, allowed, top_k, user_tier) -> list[str]:
        return []

    async def add(self, chunk) -> None:
        # Accepted and dropped: the admin upload form is still exercised end to
        # end, and nothing it files can leak into a later test's retrieval.
        return None
