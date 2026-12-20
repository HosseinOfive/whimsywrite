"""Gateway-side client for the audio_tools MCP server."""
import re

from mcp import Client

from gateway.config import settings
from gateway.services.mcp_client import unwrap
from gateway.services.spend_caps import CAP_ERROR_PREFIX


# audio-tools signals a cap refusal with a constant-prefixed code, because mcp
# 2.3.0's ToolError carries a message string and nothing else (verified: no
# `data=`, no fields). unwrap() prepends its own sentence, so the code is matched
# where it appears rather than at the start.
#
# Anchored on the prefix and the known codes, NOT on prose. An error message is
# copy; copy gets rewritten; a match on copy fails silently and downgrades a cap
# refusal to a generic 503 with no resets_at.
# The timestamp is matched by SHAPE, not as "everything up to whitespace", and
# this is now DEFENCE IN DEPTH rather than the fix.
#
# The original bug: unwrap() interpolated result.content, a list of content
# parts, so the message arrived as a pydantic repr and the code was followed by
# `', annotations=None, ...)]`. \S+ took the closing quote and comma with it,
# giving "2026-12-21T00:00:00+00:00'," and a ValueError from fromisoformat -- a
# cap refusal surfaced as a 500. That was fixed at the root, in mcp_client.py's
# error_text(), so the message is now the tool's own text.
#
# Matching by shape stays anyway: it costs nothing, and it means a future change
# to how messages are assembled cannot silently reintroduce the same class of
# failure. The unit test covers both layers, and covers them by building a real
# CallToolResult rather than a string that looks like one -- feeding the parser
# the format I assumed is exactly how the first version passed while broken.
_ISO = r"\d{4}-\d{2}-\d{2}T[\d:.]+(?:[+-]\d{2}:\d{2}|Z)?"
_CAP_ERROR_RE = re.compile(
    re.escape(CAP_ERROR_PREFIX)
    + r"(?:daily_narration_cap:(?P<resets_at>" + _ISO + r")|narration_unavailable)"
)


def parse_cap_error(message: str) -> dict | None:
    """The cap detail an audio-tools error carries, or None if it carries none.

    None means "not a cap refusal" and the caller should keep its ordinary
    failure handling. A malformed prefix is also None: a half-written code is an
    unrecognised error, not a cap, and inventing a resets_at for it would put a
    time in front of the reader that nothing supports.
    """
    match = _CAP_ERROR_RE.search(message)
    if match is None:
        return None
    if match.group("resets_at") is None:
        return {"error": "narration_unavailable"}
    return {
        "error": "daily_narration_cap",
        "resets_at": match.group("resets_at").replace("+00:00", "Z"),
    }


async def get_narration_path(turn_id: str, text: str, genre: str, user_tier: str) -> str:
    async with Client(settings.AUDIO_TOOLS_URL) as client:
        result = await client.call_tool(
            "generate_narration",
            {"turn_id": turn_id, "text": text, "genre": genre, "user_tier": user_tier},
        )
    return unwrap(result, "generate_narration")["result"]