"""Prometheus metrics for the gateway. Import-time singletons: defining a metric
twice in one process raises Duplicated timeseries."""
import time
from contextlib import asynccontextmanager
from functools import wraps

from prometheus_client import Counter, Gauge, Histogram

TURNS_SUBMITTED = Counter(
    "sf2_turns_submitted_total",
    "Turn submissions received by the gateway",
)

# Measured on the GATEWAY side, in the LangGraph node, so one observation covers
# the whole cost the user feels: A2A hop + agent + MCP + OpenAI. That is why the
# four agent services are not scraped themselves.
AGENT_LATENCY = Histogram(
    "sf2_agent_call_duration_seconds",
    "Wall time of one LangGraph node calling its A2A agent",
    ["agent", "outcome"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 4, 8, 15, 30, 60),
)

# How a submitted turn actually ended. Deliberately NOT a catch-all for every
# HTTP status: the 404 (not yours) and 400 (already ended) branches are request
# errors, and the per-route status-code metrics cover those. This counter is
# about turns that got past validation, which is what the cache ratio needs.
TURN_OUTCOMES = Counter(
    "sf2_turn_outcomes_total",
    "Outcome of a submitted turn",
    ["result"],
)

# Counted from Postgres, which is the source of truth: an inc/dec gauge in the
# routes would report 0 after a restart while the DB still held active games,
# and would be arbitrary across multiple workers. Refreshed in the background
# (see metrics_refresh.py), NOT at scrape time.
# With >1 replica each reports the same absolute number: aggregate with max(),
# never sum().
ACTIVE_GAMES = Gauge(
    "sf2_active_games",
    "Games currently in status=active, counted from Postgres",
)

# Incremented in the commit node only, so an idempotent replay of a final turn
# can never double-count an ending.
STORY_ENDINGS = Counter(
    "sf2_story_endings_total",
    "Games that reached an ending, by why they ended",
    ["ending_type"],
)

# Same metric name as audio-tools' counter, so panels aggregate across services.
REDIS_FAIL_OPEN = Counter(
    "sf2_redis_fail_open_total",
    "Times Redis was unavailable and we continued without it",
    ["operation"],
)

DEPENDENCY_CALLS = Counter(
    "sf2_dependency_calls_total",
    "Attempts to call an external dependency",
    ["dependency"],
)

DEPENDENCY_ERRORS = Counter(
    "sf2_dependency_errors_total",
    "Dependency calls that failed, by how the caller handles failure",
    ["dependency", "policy"],
)

ESSENTIAL = "essential"
BEST_EFFORT = "best_effort"

REDIS = "redis"
AUDIO_TOOLS = "audio_tools"

# The policy belongs to the CALL SITE, not to the dependency: world_builder is
# best-effort because graph.py catches it and narrative_director is essential
# because graph.py lets it propagate. Deriving the label from this one map means
# two call sites can never disagree about the same dependency.
#
# lore retrieval is NOT a separate entry: lore_client.py IS the world_builder
# call path, so a second label would be a duplicate series for one hop.
DEPENDENCY_POLICIES = {
    "world_builder": BEST_EFFORT,
    "narrative_director": ESSENTIAL,
    "ending_evaluator": ESSENTIAL,
    "character_director": BEST_EFFORT,
    AUDIO_TOOLS: ESSENTIAL,
    REDIS: BEST_EFFORT,
}

AGENTS = ("world_builder", "narrative_director", "ending_evaluator", "character_director")
OUTCOMES = ("ok", "error")

# completed = pipeline ran and committed; replayed = idempotent replay of an
# already-committed turn (the story-turn cache: served from Postgres, no OpenAI);
# lock_busy = duplicate still in flight; conflict = stale turn_number or lost race.
# failed = an essential agent raised; the request becomes a 502. Including it
# lets sum(sf2_turn_outcomes_total) reconcile with sf2_turns_submitted_total.
TURN_RESULTS = ("completed", "replayed", "lock_busy", "conflict", "failed")

# "unknown" guards should_end arriving with no ending_type: that would be a bug,
# and a bounded extra value surfaces it instead of crashing on labels(None).
ENDING_TYPES = ("progress_100", "turn_limit", "unknown")

LOCK_TURN = "turn_lock"
LOCK_TURN_RELEASE = "turn_lock_release"
REDIS_OPERATIONS = (LOCK_TURN, LOCK_TURN_RELEASE)

# Pre-create every combination so the series exist at 0; otherwise rate()
# returns nothing and the ratio panels break until the first event of each kind.
for _r in TURN_RESULTS:
    TURN_OUTCOMES.labels(_r)
for _o in REDIS_OPERATIONS:
    REDIS_FAIL_OPEN.labels(_o)
for _e in ENDING_TYPES:
    STORY_ENDINGS.labels(_e)
# Only the real (dependency, policy) pair for each: a dependency has exactly one
# policy at its call site, so pre-creating both would invent an empty series.
for _d, _p in DEPENDENCY_POLICIES.items():
    DEPENDENCY_CALLS.labels(_d)
    DEPENDENCY_ERRORS.labels(_d, _p)
for _a in AGENTS:
    for _o in OUTCOMES:
        AGENT_LATENCY.labels(agent=_a, outcome=_o)


@asynccontextmanager
async def dependency(name: str):
    """Count one attempt, and count a failure on the way out.

    Pairing both here means a call cannot be counted without its error path
    being wired -- which matters most for the best-effort callers that catch,
    log and continue, where timed_node() only ever sees a success.
    """
    DEPENDENCY_CALLS.labels(name).inc()
    try:
        yield
    except Exception:
        DEPENDENCY_ERRORS.labels(name, DEPENDENCY_POLICIES[name]).inc()
        raise


def timed_node(agent: str):
    """Time one LangGraph node. Records on every exit path, success or raise."""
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
