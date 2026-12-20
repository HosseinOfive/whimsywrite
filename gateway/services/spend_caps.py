"""Global daily spend caps, counted in Redis, failing CLOSED.

WHY THESE FAIL CLOSED AND THE TURN LOCK FAILS OPEN
--------------------------------------------------
Both are Redis features in this system and they behave in OPPOSITE directions
on a Redis outage. That is deliberate, and the difference is what each one
protects:

  services/locks.py       fails OPEN.  Losing the turn lock costs at most one
                                      duplicated turn -- a few cents -- and
                                      correctness still comes from Postgres'
                                      UNIQUE (game_id, turn_number). Refusing
                                      every turn because a cache is down would
                                      take the whole site offline to save cents.

  this module             fails CLOSED. Losing the counter means no limit at
                                      all, and the thing on the other side of
                                      the limit is an open-registration public
                                      site that spends OpenAI money per request.
                                      An unbounded bill is not recoverable the
                                      way a duplicate turn is.

A guard that fails open is not a guard; it is a log line about a guard.

ATOMICITY
---------
INCR, compare, and DECR-on-refusal must be one operation, or N concurrent turns
all read N-1 and all admit. Redis runs a Lua script atomically against a single
key, which makes "reserve or refuse" indivisible without a lock of its own.

DUPLICATED, ON PURPOSE
----------------------
Two identical copies of this module exist:

    gateway/services/spend_caps.py
    mcp_servers/audio_tools/spend_caps.py

The two services have separate Docker build contexts (./gateway and
./mcp_servers/audio_tools), siblings with no shared parent in either, so a
common module cannot be imported without inventing a shared package and a
build-context change for one file.

The duplication is the lesser evil, but it IS an evil: the copies must stay
identical apart from the metrics import, which differs because the gateway's
metrics are a package and audio-tools' are a flat module.
scripts/check_cap_twins.sh asserts exactly that, so a change to one that forgets
the other fails a check instead of producing two services that disagree about
what a day is.
"""
import logging
from datetime import datetime, timedelta, timezone

from redis.exceptions import RedisError

from gateway.metrics import CAP_REFUSALS, CAP_USED

logger = logging.getLogger(__name__)

# Two days, so a counter outlives the day it counts even for a reader in the
# furthest timezone looking at "today". It is not a correctness input -- the
# date is IN the key, so yesterday's key is simply never touched again -- only
# a garbage-collection bound, which is why it can be generous.
CAP_TTL_SECONDS = 48 * 60 * 60

# How a cap refusal crosses the MCP boundary.
#
# Checked, not assumed: mcp 2.3.0's ToolError is a plain Exception subclass with
# no structured-data channel -- `MCPServerError.__init__(*args, **kwargs)`, no
# `data=`, no fields -- so the only thing that reaches the caller is the message
# string. A prefix is therefore the mechanism, and it is a CONSTANT because the
# alternative is matching English prose: "Narration is temporarily unavailable"
# gets reworded one day by someone improving the copy, and a match on it fails
# silently, turning a cap refusal into a generic 503 with no resets_at.
#
#   SF2_CAP:daily_narration_cap:<ISO-8601 UTC>
#   SF2_CAP:narration_unavailable
CAP_ERROR_PREFIX = "SF2_CAP:"


# Returns the new count when the reservation is granted, or -1 when refused.
#
# The TTL is (re)applied when the key is new OR when it somehow has none: a key
# that lost its expiry would otherwise sit in Redis forever. That cannot corrupt
# a count -- the UTC date is part of the key, so each day starts fresh
# regardless -- but on a long-lived instance it leaks one key per cap per day,
# and the whole point of this module is to bound things.
_RESERVE = """
local n = redis.call('INCR', KEYS[1])
if n == 1 or redis.call('TTL', KEYS[1]) < 0 then
    redis.call('EXPIRE', KEYS[1], ARGV[2])
end
if n > tonumber(ARGV[1]) then
    redis.call('DECR', KEYS[1])
    return -1
end
return n
"""


class CapReached(Exception):
    """The day's allowance is spent. Carries when it resets, for Retry-After."""

    def __init__(self, cap: str, resets_at: datetime):
        super().__init__(f"daily cap '{cap}' reached")
        self.cap = cap
        self.resets_at = resets_at


class CapUnavailable(Exception):
    """Redis could not be reached, so the cap cannot be enforced. Fail closed."""

    def __init__(self, cap: str):
        super().__init__(f"daily cap '{cap}' could not be checked")
        self.cap = cap


def utc_now() -> datetime:
    """The clock, as one function, so tests can substitute it.

    Injectable because the day boundary is the one piece of behaviour here that
    is impossible to exercise otherwise: a test for "23:59:59 and 00:00:00 use
    different keys" cannot wait for midnight.
    """
    return datetime.now(timezone.utc)


def day_key(cap: str, now: datetime | None = None) -> str:
    """sf2:cap:<cap>:<YYYY-MM-DD>, in UTC.

    UTC, not local time, because the counter is global and the server's notion
    of "today" must not shift with a timezone database update or a region move.
    """
    stamp = (now or utc_now()).astimezone(timezone.utc)
    return f"sf2:cap:{cap}:{stamp.strftime('%Y-%m-%d')}"


def next_reset(now: datetime | None = None) -> datetime:
    """The next UTC midnight: when the current day's allowance returns."""
    stamp = (now or utc_now()).astimezone(timezone.utc)
    midnight = stamp.replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight + timedelta(days=1)


async def reserve(client, cap: str, limit: int, now: datetime | None = None) -> int:
    """Take one unit of today's allowance, or raise.

    Raises CapReached when the day is spent and CapUnavailable when Redis cannot
    answer. Both are refusals: there is no return value that means "proceed
    unchecked".

    A reservation is NOT refunded if the work it covers later fails. By the time
    anything downstream can fail, the money may already have been spent -- the
    OpenAI call is made, billed, and only then does a commit or a later agent
    break. Refunding would let a failing pipeline retry against the same cap
    indefinitely, which is precisely the runaway this exists to prevent.
    """
    moment = now or utc_now()
    key = day_key(cap, moment)
    try:
        count = await client.eval(_RESERVE, 1, key, limit, CAP_TTL_SECONDS)
    except RedisError:
        CAP_REFUSALS.labels(cap, "redis_unavailable").inc()
        logger.warning(
            "Redis unavailable; refusing %s (fail closed -- an unenforceable "
            "spend cap is not a spend cap)", cap,
        )
        raise CapUnavailable(cap) from None

    if count == -1:
        CAP_REFUSALS.labels(cap, "cap_reached").inc()
        logger.warning("daily cap %s reached (limit %s)", cap, limit)
        raise CapReached(cap, next_reset(moment))

    CAP_USED.labels(cap).set(count)
    return count
