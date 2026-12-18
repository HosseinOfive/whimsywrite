"""Prometheus metrics for story_tools. Import-time singletons: defining a metric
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

# A model that ignores the prompt's progress range is a correctness problem, not
# just a cosmetic one: a delta of 0 makes progress_100 unreachable and stalls the
# story forever. Clamping without counting would hide that, so count it.
PROGRESS_CLAMPED = Counter(
    "sf2_progress_delta_clamped_total",
    "Model-returned progress_delta that fell outside the prompted range",
    ["direction"],
)

CLAMP_DIRECTIONS = ("low", "high")

# Faked calls are counted here and NOWHERE else: they add no tokens and no cost,
# so sf2_llm_cost_usd_total stays a record of real spend by construction. That is
# stronger than labelling the cost series "fake", which would still put test runs
# in the same metric as money and rely on every query remembering to filter.
FAKE_LLM_CALLS = Counter(
    "sf2_fake_llm_calls_total",
    "Tool calls answered from canned data instead of OpenAI (end-to-end runs)",
    ["tool"],
)

for _d in CLAMP_DIRECTIONS:
    PROGRESS_CLAMPED.labels(_d)

# "unknown" is the fallback for callers that send no tier (e.g. lore uploads).
TIERS = ("free", "premium", "admin", "unknown")
KINDS = ("prompt", "completion")

# Which model each tool actually sends. Keeping this explicit makes the series
# count auditable: 3 pairs x 4 tiers x 2 kinds = 24 token series, 12 cost series.
TOOL_MODELS = (
    ("generate_story", "gpt-4o"),
    ("extract_memory", "gpt-4o-mini"),
    ("generate_ending", "gpt-4o"),
)


def normalize_tier(value) -> str:
    """Validate against the fixed set BEFORE it becomes a label, so a junk value
    from a caller can never create a new time series."""
    return value if value in TIERS else "unknown"


# Pre-create every combination so the series exist at 0; otherwise rate()
# returns nothing and the ratio panels break until the first event.
for _tool, _model in TOOL_MODELS:
    FAKE_LLM_CALLS.labels(_tool)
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
