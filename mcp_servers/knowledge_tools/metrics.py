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
)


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
