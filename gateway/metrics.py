from prometheus_client import Counter

import time
from functools import wraps
from prometheus_client import Counter, Histogram



TURNS_SUBMITTED = Counter(
    "sf2_turns_submitted_total",
    "Turn submissions received by the gateway",
)




AGENT_LATENCY = Histogram(
    "sf2_agent_call_duration_seconds",
    "Wall time of one LangGraph node calling its A2A agent",
    ["agent", "outcome"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 4, 8, 15, 30, 60),
)

def timed_node(agent: str):
    def decorator(fn):
        @wraps(fn)
        async def wrapper(*args, **kwargs):
            start = time.perf_counter()
            outcome = "error"
            try:
                result = await fn(*args, **kwargs)
                outcome = "ok"
                return result
            finally:
                AGENT_LATENCY.labels(agent=agent, outcome=outcome).observe(
                    time.perf_counter() - start
                )
        return wrapper
    return decorator