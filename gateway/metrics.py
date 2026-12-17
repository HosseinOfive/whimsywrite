from prometheus_client import Counter

TURNS_SUBMITTED = Counter(
    "sf2_turns_submitted_total",
    "Turn submissions received by the gateway",
)