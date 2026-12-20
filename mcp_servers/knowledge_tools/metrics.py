"""Prometheus metrics for knowledge_tools. Import-time singletons: defining a metric
twice in one process raises Duplicated timeseries."""
from prometheus_client import Counter

LLM_TOKENS = Counter(
    "sf2_llm_tokens_total",
    "OpenAI tokens consumed",
    ["tool", "model", "kind", "user_tier"],      # kind = prompt | completion
)

LLM_COST_USD = Counter(
    "sf2_llm_cost_usd_total",
    "Estimated OpenAI spend in USD",
    ["tool", "model", "user_tier"],
)

# USD per 1M tokens, (input, output). Cost is recorded at CALL time, so a later
# price change never rewrites history.
# The planner's model. Named here as well as in main.py because the pre-created
# series below must agree with what the tool actually sends; a mismatch would
# leave the real label uninitialised and the pre-created one permanently at 0.
PLANNER_MODEL = "gpt-4o-mini"

PRICES = {
    "gpt-4o": (2.50, 10.00),
    "gpt-4o-mini": (0.15, 0.60),
    "text-embedding-3-small": (0.02, 0.0),
}

# "unknown" is the fallback for callers that send no tier (e.g. lore uploads).
TIERS = ("free", "premium", "admin", "unknown")
KINDS = ("prompt", "completion")

# Which model each tool actually sends. search_lore and upload_lore are split
# apart (they were both "embed_text") because one is per-turn and user-driven
# while the other is an occasional admin job: averaging them hides both.
TOOL_MODELS = (
    ("search_lore", "text-embedding-3-small"),
    ("upload_lore", "text-embedding-3-small"),
    # The lore planner. It lived in narrative_director until Phase 9 step 2, where
    # it called OpenAI from inside an agent -- above this layer, so neither series
    # below could see it and its spend was invisible by construction. Moving the
    # call into a tool is what makes this line possible.
    ("plan_lore_search", PLANNER_MODEL),
)


# Faked calls are counted here and NOWHERE else: they add no tokens and no cost,
# so sf2_llm_cost_usd_total stays a record of real spend by construction. Mirrors
# story_tools/metrics.py -- knowledge-tools had no such counter until the planner
# arrived, because its fake (a store that returns nothing) bought nothing and so
# had nothing to count. The planner does call OpenAI, so now it needs one.
FAKE_LLM_CALLS = Counter(
    "sf2_fake_llm_calls_total",
    "Tool calls answered from canned data instead of OpenAI (end-to-end runs)",
    ["tool"],
)
FAKE_LLM_CALLS.labels("plan_lore_search")


def normalize_tier(value) -> str:
    """Validate against the fixed set BEFORE it becomes a label, so a junk value
    from a caller can never create a new time series."""
    return value if value in TIERS else "unknown"


# Pre-create every combination so the series exist at 0; otherwise rate()
# returns nothing and the ratio panels break until the first event.
for _tool, _model in TOOL_MODELS:
    for _tier in TIERS:
        LLM_COST_USD.labels(_tool, _model, _tier)
        for _kind in KINDS:
            LLM_TOKENS.labels(_tool, _model, _kind, _tier)


def record_usage(tool: str, model: str, usage, user_tier: str) -> None:
    if usage is None:
        return
    tier = normalize_tier(user_tier)
    p = usage.prompt_tokens
    c = getattr(usage, "completion_tokens", 0) or 0
    LLM_TOKENS.labels(tool, model, "prompt", tier).inc(p)
    LLM_TOKENS.labels(tool, model, "completion", tier).inc(c)
    if model in PRICES:
        pin, pout = PRICES[model]
        LLM_COST_USD.labels(tool, model, tier).inc((p * pin + c * pout) / 1_000_000)
