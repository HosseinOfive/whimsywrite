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

from mcp.types import CallToolResult, TextContent  # noqa: E402

from gateway.services.audio_client import parse_cap_error  # noqa: E402
from gateway.services.mcp_client import error_text, unwrap  # noqa: E402

PREFIX = "MCP tool generate_narration failed: "   # what unwrap() prepends


def wire(code: str) -> str:
    """The message a real errored tool result produces, built from the SDK's own
    types and pushed through the real unwrap().

    Not a string I wrote to look like the wire format. The first version of this
    test used exactly such a string, got it subtly wrong, and passed green while
    the parser returned 500s in production -- it was testing the format I
    assumed. Constructing a CallToolResult and calling unwrap() means the test
    fails if EITHER side of the contract moves: the SDK's shape, or our
    flattening of it.
    """
    result = CallToolResult(
        content=[TextContent(type="text", text=f"Error executing tool generate_narration: {code}")],
        isError=True,
    )
    try:
        unwrap(result, "generate_narration")
    except RuntimeError as exc:
        return str(exc)
    raise AssertionError("unwrap did not raise on an errored result")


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
        "through a real CallToolResult + unwrap: the cap",
        wire("SF2_CAP:daily_narration_cap:2026-12-21T00:00:00+00:00"),
        {"error": "daily_narration_cap", "resets_at": "2026-12-21T00:00:00Z"},
    ),
    (
        "through a real CallToolResult + unwrap: Redis down",
        wire("SF2_CAP:narration_unavailable"),
        {"error": "narration_unavailable"},
    ),
    (
        "through a real CallToolResult + unwrap: an ordinary error",
        wire("TimeoutError: Timed out waiting for narration 1234.mp3"),
        None,
    ),
    (
        "a timestamp with microseconds still parses",
        wire("SF2_CAP:daily_narration_cap:2026-12-21T00:00:00.123456+00:00"),
        {"error": "daily_narration_cap", "resets_at": "2026-12-21T00:00:00.123456Z"},
    ),
]


def unwrap_cases() -> list[tuple[str, bool, str]]:
    """unwrap()'s own contract: the message is the tool's text, not a repr of the
    content list. Asserted directly, because parse_cap_error's shape matching is
    now only defence in depth -- if unwrap regresses, the parser would still cope
    and nothing else would tell us the logs had filled with TextContent(...)."""
    plain = wire("TimeoutError: boom")
    multi = CallToolResult(
        content=[TextContent(type="text", text="first"), TextContent(type="text", text="second")],
        isError=True,
    )
    empty = CallToolResult(content=[], isError=True)
    return [
        ("the message is the tool's own text", "boom" in plain, plain),
        ("no TextContent( repr leaks into it", "TextContent(" not in plain, plain),
        ("no annotations=None noise", "annotations=" not in plain, plain),
        ("several text parts are joined", error_text(multi) == "first; second", error_text(multi)),
        ("an empty content list still says something",
         error_text(empty) != "", repr(error_text(empty))),
    ]


def main() -> int:
    failures = 0
    total = 0
    print("unwrap() flattens the content list:")
    for name, ok, detail in unwrap_cases():
        total += 1
        failures += not ok
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
        if not ok:
            print(f"        got {detail!r}")

    print("\nparse_cap_error:")
    for name, message, expected in CASES:
        total += 1
        got = parse_cap_error(message)
        ok = got == expected
        failures += not ok
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
        if not ok:
            print(f"        expected {expected!r}")
            print(f"        got      {got!r}")
    print(f"\n{total - failures} passed, {failures} failed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
