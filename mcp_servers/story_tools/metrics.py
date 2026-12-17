from prometheus_client import Counter

LLM_TOKENS = Counter(
    "sf2_llm_tokens_total",
    "OpenAI tokens consumed",
    ["tool", "model", "kind"],          # kind = prompt | completion
)

LLM_COST_USD = Counter(
    "sf2_llm_cost_usd_total",
    "Estimated OpenAI spend in USD",
    ["tool", "model"],
)

PRICES = {
    "gpt-4o": (2.50, 10.00),
    "gpt-4o-mini": (0.15, 0.60),
}

def record_usage(tool: str, model: str, usage) -> None:
    if usage is None:
        return
    p, c = usage.prompt_tokens, usage.completion_tokens
    LLM_TOKENS.labels(tool, model, "prompt").inc(p)
    LLM_TOKENS.labels(tool, model, "completion").inc(c)
    if model in PRICES:
        pin, pout = PRICES[model]
        LLM_COST_USD.labels(tool, model).inc((p * pin + c * pout) / 1_000_000)