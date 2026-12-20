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

# How a turn SUBMISSION ended. Every branch that reaches the handler body is
# counted exactly once, so sum(sf2_turn_outcomes_total) ==
# sf2_turns_submitted_total always holds -- which is what makes the invariant
# usable for spotting a dropped increment. (422s are rejected by pydantic before
# the body runs, so they increment neither counter and the identity survives.)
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
# failed        = an essential agent raised; the request becomes a 502
# not_found     = 404, game does not exist or is not this user's
# already_ended = 400, the story is already over
# The last two never become turns, but they DO reach the handler and are already
# counted as submissions, so they must appear here or the identity above is a
# lie. They also carry information the HTTP metric cannot: status is grouped to
# 4xx there, so a 404 and a 409 are indistinguishable.
TURN_RESULTS = ("completed", "replayed", "lock_busy", "conflict", "failed",
                "not_found", "already_ended",
                # Refused by the daily turn cap, and refused because the cap
                # could not be checked. Both are submissions that spent nothing,
                # and they are kept apart because they mean different things to
                # an operator: the first is the budget working, the second is
                # Redis being down.
                "cap_reached", "cap_unavailable")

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

# --- Spend caps (Phase 9 step 2) ---
#
# Low cardinality on purpose: `cap` is one of a fixed pair and `reason` one of
# two. No user id, no game id, no tier. A refusal series per user would let an
# open-registration site create unbounded time series -- a denial of service
# against the monitoring rather than the app, and the classic way a metrics
# bill outgrows the thing it measures.
CAP_REFUSALS = Counter(
    "sf2_spend_cap_refusals_total",
    "Requests refused by a daily spend cap",
    ["cap", "reason"],       # reason = cap_reached | redis_unavailable
)

# A gauge, not a counter: it answers "how much of today is gone", which goes
# down at midnight. Set on each successful reservation from the value Redis
# returned, so it reports what the counter actually holds rather than what this
# process believes -- several gateway replicas share one counter.
CAP_USED = Gauge(
    "sf2_spend_cap_used",
    "Units of today's allowance consumed, as last observed",
    ["cap"],
)

CAP_NAMES = ("daily_turns", "daily_narration")
CAP_REFUSAL_REASONS = ("cap_reached", "redis_unavailable")

for _cap in CAP_NAMES:
    CAP_USED.labels(_cap)
    for _reason in CAP_REFUSAL_REASONS:
        CAP_REFUSALS.labels(_cap, _reason)
