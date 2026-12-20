"""Premium-only TTS narration for story turns."""
import logging
from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse

from gateway.database import get_pool
from gateway.metrics import AUDIO_TOOLS, dependency
from gateway.middleware.auth import CurrentUser, get_current_user
from gateway.middleware.rbac import require_tier
from gateway.services.audio_client import get_narration_path, parse_cap_error

router = APIRouter()
logger = logging.getLogger(__name__)


@router.get("/{turn_id}", dependencies=[Depends(require_tier("premium"))])
async def narrate_turn(
    turn_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
):
    """Return the narrated audio (mp3) for one of the current user's turns."""
    async with get_pool().acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT t.story_segment, ge.name AS genre
            FROM turns t
            JOIN games g   ON g.id = t.game_id
            JOIN genres ge ON ge.id = g.genre_id
            WHERE t.id = $1 AND g.user_id = $2
            """,
            turn_id, current_user.id,
        )
    if row is None:
        raise HTTPException(status_code=404, detail="Turn not found.")

    try:
        async with dependency(AUDIO_TOOLS):
            path = await get_narration_path(
                str(turn_id), row["story_segment"], row["genre"], current_user.tier,
            )
    except Exception as exc:
        # A cap refusal is a 503 like any other narration failure, but it is a
        # DIFFERENT 503: it has a reset time, it is not an outage, and the reader
        # should be told their narration will come back rather than that
        # something is broken. Discriminated on the machine-readable code
        # audio-tools sends, never on the message's wording.
        cap = parse_cap_error(str(exc))
        if cap is not None:
            logger.info("narration refused by cap for turn %s: %s", turn_id, cap["error"])
            headers = None
            if "resets_at" in cap:
                # Best-effort: Retry-After is a nicety, the 503 and its code are
                # the contract. An earlier version let a bad timestamp raise here
                # and the whole refusal became a 500 -- the reader got "something
                # broke" instead of "narration returns at midnight", which is the
                # worse answer by far. A formatting problem must not escalate.
                try:
                    seconds = max(1, int(
                        (datetime.fromisoformat(cap["resets_at"].replace("Z", "+00:00"))
                         - datetime.now(timezone.utc)).total_seconds()
                    ))
                    headers = {"Retry-After": str(seconds)}
                except ValueError:
                    logger.warning("unparseable resets_at from audio-tools: %r",
                                   cap["resets_at"])
            raise HTTPException(status_code=503, detail=cap, headers=headers) from None
        logger.exception("Narration failed for turn %s", turn_id)
        # Still a plain string, so `detail` is a union the client discriminates
        # on shape: an object is a cap, a string is an ordinary failure.
        raise HTTPException(status_code=503, detail="Narration is temporarily unavailable.")

    return FileResponse(path, media_type="audio/mpeg")