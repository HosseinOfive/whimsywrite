"""Unit test for parse_cap_error: the one place a narration cap is recognised.

Standalone and assertion-based, matching the repo's existing test_client.py
style (no pytest dependency in any image). Run it inside the api container:

    docker compose exec -T api python -I gateway/test_cap_errors.py

sys.path is set explicitly below because `python -I` implies `-P`, which keeps
the working directory OFF sys.path -- so `import gateway` fails without it. The
same trap bit scripts/check_fake_guards.sh in Phase 9 step 1.

It exists because this parser is the single point where a machine-readable code
is turned back into a user-visible outcome. If it silently stops matching, a
cap refusal degrades into a generic "temporarily unavailable" with no reset
time -- the failure is invisible, which is exactly the kind that needs a test.
"""
import sys

sys.path.insert(0, "/app")

from gateway.services.audio_client import parse_cap_error  # noqa: E402

PREFIX = "MCP tool generate_narration failed: "   # what unwrap() wraps it in

# What the message ACTUALLY looks like crossing the wire: unwrap() interpolates
# result.content, which is a list of TextContent objects, so their repr lands in
# the string -- quotes, commas and all. The first version of this test used only
# the clean form above and passed while the parser was broken, because \S+ was
# capturing the closing quote and comma into the timestamp. A test that feeds a
# parser the format you assumed proves nothing about the format you receive.
WIRE = (
    "MCP tool generate_narration failed: [TextContent(type='text', "
    "text='Error executing tool generate_narration: {code}', "
    "annotations=None, meta=None)]"
)

CASES = [
    # (name, message, expected)
    (
        "daily_narration_cap, with the reset time",
        PREFIX + "SF2_CAP:daily_narration_cap:2026-12-21T00:00:00+00:00",
        {"error": "daily_narration_cap", "resets_at": "2026-12-21T00:00:00Z"},
    ),
    (
        "narration_unavailable, Redis down",
        PREFIX + "SF2_CAP:narration_unavailable",
        {"error": "narration_unavailable"},
    ),
    (
        "malformed prefix is NOT a cap",
        PREFIX + "SF2_CAP:daily_narration_c",
        None,
    ),
    (
        "an unknown code after a valid prefix is NOT a cap",
        PREFIX + "SF2_CAP:something_else:2026-12-21T00:00:00+00:00",
        None,
    ),
    (
        "an ordinary failure stays an ordinary failure",
        PREFIX + "TimeoutError: Timed out waiting for narration 1234.mp3",
        None,
    ),
    (
        "prose mentioning a cap is not a cap -- only the code counts",
        PREFIX + "the daily narration cap was reached",
        None,
    ),
    (
        "REAL wire format: cap, wrapped in a TextContent repr",
        WIRE.format(code="SF2_CAP:daily_narration_cap:2026-12-21T00:00:00+00:00"),
        {"error": "daily_narration_cap", "resets_at": "2026-12-21T00:00:00Z"},
    ),
    (
        "REAL wire format: Redis down, wrapped in a TextContent repr",
        WIRE.format(code="SF2_CAP:narration_unavailable"),
        {"error": "narration_unavailable"},
    ),
    (
        "a timestamp with microseconds still parses",
        WIRE.format(code="SF2_CAP:daily_narration_cap:2026-12-21T00:00:00.123456+00:00"),
        {"error": "daily_narration_cap", "resets_at": "2026-12-21T00:00:00.123456Z"},
    ),
]


def main() -> int:
    failures = 0
    for name, message, expected in CASES:
        got = parse_cap_error(message)
        ok = got == expected
        failures += not ok
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
        if not ok:
            print(f"        expected {expected!r}")
            print(f"        got      {got!r}")
    print(f"\n{len(CASES) - failures} passed, {failures} failed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
