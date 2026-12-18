"""Canned, schema-valid answers for the default end-to-end run.

The fake lives HERE, in the tool body, above the OpenAI call and below MCP.
That placement is the whole point: A2A, LangGraph, the Redis turn lock,
Postgres, the SSE stream, the cookie and every metric above this line still run
exactly as they do in production. The only thing replaced is the part that
costs money and returns something different every time.

progress_delta is pinned to PROGRESS_MAX, so a story climbs 0 -> 25 -> 50 ->
75 -> 100 and ends with progress_100 on its fourth turn. That is short enough
for a test to sit through and long enough to exercise a real transcript, the
pilcrow on later turns, and a resync.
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

# Refuse to start rather than let a production deploy quietly serve canned
# fiction. Import-time, so the container dies on boot instead of on the first
# turn, when it would already have taken someone's money.
if FAKE_LLM and APP_ENV not in _FAKE_IS_ALLOWED_IN:
    raise RuntimeError(
        f"FAKE_LLM is set with APP_ENV={APP_ENV or '<unset>'}. The fake exists "
        f"for the end-to-end suite and runs only when APP_ENV is one of "
        f"{sorted(_FAKE_IS_ALLOWED_IN)}; refusing to start."
    )

# A segment long enough to read like one: the paced reveal, the drop cap on the
# opening turn and the 66ch measure all need real text to be worth asserting on.
_OPENING = (
    "Rain had been falling on the lower terraces since before anyone thought to "
    "measure it, and the archive doors stood open anyway. A clerk who had not "
    "given a name set a ledger on the counter, turned it around, and waited. The "
    "page was blank except for a date some years out of step with the one outside."
)

_CONTINUATION = (
    "The corridor gave onto a room that had been catalogued and then forgotten, "
    "which in this building amounted to the same precaution twice. Somewhere "
    "below, a mechanism counted off the hour it had been counting since the "
    "terraces were dry. What had just been decided settled into the record, and "
    "the record, as ever, declined to comment."
)

# Three distinct, stable options. Distinct matters: the UI keys choice rows by
# their text, and the test selects one by keyboard.
_CHOICES = [
    "Sign the ledger and ask what the date means.",
    "Leave the ledger unsigned and follow the corridor.",
    "Ask the clerk who last signed it.",
]


def fake_story(user_choice: str, progress: int, progress_max: int) -> dict:
    """One canned beat. Distinct per turn, identical across runs."""
    if user_choice:
        segment = f"{_CONTINUATION} (You chose: {user_choice}. Progress {progress}.)"
    else:
        segment = _OPENING
    return {
        "story_segment": segment,
        "choices": list(_CHOICES),
        "progress_delta": progress_max,
    }


def fake_memory(turn_number: int) -> dict:
    """A small, growing cast, so memory is exercised rather than stubbed empty."""
    return {
        "new_facts": [f"The ledger was opened on turn {turn_number}."],
        "characters": [
            {
                "name": "The clerk",
                "personality": "patient, unhurried, gives no name",
                "relationship": "unreadable",
                "last_seen_turn": turn_number,
            }
        ],
    }


def fake_ending(ending_type: str) -> dict:
    return {
        "ending_summary": (
            "The ledger closed on a date that still did not match the one outside, "
            "and the clerk filed it without remark. What had been decided along the "
            "way stayed decided. "
            f"(This story ended because of {ending_type}.)"
        )
    }
