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

# Fail CLOSED. The guard below allows the fake only in environments that have
# named themselves as non-production; anything else -- a typo, an unknown value,
# or no APP_ENV at all -- counts as production.
#
# The earlier version asked `APP_ENV == "production"`, which meant any host that
# simply never set the variable (Elastic Beanstalk, a fresh ECS task definition,
# a Kubernetes manifest nobody finished) sailed past it. A guard whose protection
# depends on a deployment remembering to opt IN to being guarded protects the
# deployments that were never at risk.
_FAKE_IS_ALLOWED_IN = frozenset({"development", "test"})

APP_ENV = os.getenv("APP_ENV", "")
FAKE_LLM = os.getenv("FAKE_LLM") == "1"

if FAKE_LLM and APP_ENV not in _FAKE_IS_ALLOWED_IN:
    raise RuntimeError(
        f"FAKE_LLM is set with APP_ENV={APP_ENV or '<unset>'}. The fake exists "
        f"for the end-to-end suite and runs only when APP_ENV is one of "
        f"{sorted(_FAKE_IS_ALLOWED_IN)}; refusing to start."
    )


class FakeLoreStore:
    """Same two methods the real store exposes, both inert."""

    async def search(self, query, genre, allowed, top_k, user_tier) -> list[str]:
        return []

    async def add(self, chunk) -> None:
        # Accepted and dropped: the admin upload form is still exercised end to
        # end, and nothing it files can leak into a later test's retrieval.
        return None


# --- The lore planner's canned answers ---
#
# The planner is a LOOP, so a fake that always returns a query would spin until
# MAX_ROUNDS and a fake that never returns one would leave the search path
# untested. One query on the first round and a stop on the second exercises both
# branches in every faked turn, and makes the round count deterministic: exactly
# two planner calls per turn, which is what the metric assertions rely on.
#
# The query is answered by FakeLoreStore.search with no lore, so the turn then
# takes the "planner found nothing new" path -- a state story-tools already
# handles, not a special one.
FAKE_PLANNER_QUERY = "the setting's recent history"


def fake_lore_plan(previous_queries: int) -> dict:
    """Round 1 searches, every later round stops. Keyed off how many queries the
    caller reports having already made, because the tool itself is stateless."""
    if previous_queries == 0:
        return {"need_more": True, "query": FAKE_PLANNER_QUERY}
    return {"need_more": False, "query": ""}
