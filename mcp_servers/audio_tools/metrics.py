"""Prometheus metrics for audio_tools. Import-time singletons: defining a metric
twice in one process raises Duplicated timeseries."""
from prometheus_client import Counter, Gauge

TTS_MODEL = "gpt-4o-mini-tts"

TTS_CALLS = Counter(
    "sf2_tts_calls_total",
    "OpenAI text-to-speech generations",
    ["model", "user_tier"],
)

TTS_CHARS = Counter(
    "sf2_tts_input_chars_total",
    "Characters of text sent to text-to-speech",
    ["model", "user_tier"],
)

TTS_COST_EST = Counter(
    "sf2_tts_cost_usd_estimated_total",
    "Estimated TTS spend (the speech API returns no usage)",
    ["model", "user_tier"],
)

# Successful narration outcomes only. Failures are counted gateway-side as
# dependency errors: if they shared this denominator, the cache-hit-rate panel
# would RISE during an audio outage.
AUDIO_REQUESTS = Counter(
    "sf2_audio_requests_total",
    "Narration requests by how they were served (successes only)",
    ["result"],
)

# Same metric name as the gateway's, so panels aggregate across services.
# Faked narration is counted here and nowhere else: no TTS_CALLS, no TTS_CHARS,
# no TTS_COST_EST. The spend metrics stay a record of real spend by construction.
FAKE_TTS_CALLS = Counter(
    "sf2_fake_llm_calls_total",
    "Narration served from canned audio instead of OpenAI (end-to-end runs)",
    ["tool"],
)
FAKE_TTS_CALLS.labels("generate_narration")

REDIS_FAIL_OPEN = Counter(
    "sf2_redis_fail_open_total",
    "Times Redis was unavailable and we continued without it",
    ["operation"],
)

RESULTS = ("hit", "hit_file", "hit_after_lock", "waited", "generated")
OPERATIONS = ("audio_lookup", "audio_lock", "audio_index", "audio_release")

# Narration is premium/admin only, but label every tier anyway: a "free" series
# that stops being flat is a bug in the tier gate, and a panel can only show
# that if the series exists.
TIERS = ("free", "premium", "admin", "unknown")


def normalize_tier(value) -> str:
    """Validate against the fixed set BEFORE it becomes a label, so a junk value
    from a caller can never create a new time series."""
    return value if value in TIERS else "unknown"

# Pre-create every label combination so the series exist at 0. Without this,
# rate() over a never-yet-incremented series returns nothing and the ratio
# panels break until the first event of each kind.
for _r in RESULTS:
    AUDIO_REQUESTS.labels(_r)
for _o in OPERATIONS:
    REDIS_FAIL_OPEN.labels(_o)
for _c in (TTS_CALLS, TTS_CHARS, TTS_COST_EST):
    for _t in TIERS:
        _c.labels(TTS_MODEL, _t)

CHARS_PER_MINUTE = 900       # ~150 spoken words/min x ~6 chars per word
USD_PER_MINUTE = 0.015       # OpenAI's published estimate for gpt-4o-mini-tts


def record_tts(model: str, text: str, user_tier: str) -> None:
    n = len(text)
    tier = normalize_tier(user_tier)
    TTS_CALLS.labels(model, tier).inc()
    TTS_CHARS.labels(model, tier).inc(n)
    TTS_COST_EST.labels(model, tier).inc(n / CHARS_PER_MINUTE * USD_PER_MINUTE)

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
