"""Premium-only TTS narration for story turns."""
import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse

from gateway.database import get_pool
from gateway.metrics import AUDIO_TOOLS, dependency
from gateway.middleware.auth import CurrentUser, get_current_user
from gateway.middleware.rbac import require_tier
from gateway.services.audio_client import get_narration_path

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
    except Exception:
        logger.exception("Narration failed for turn %s", turn_id)
        raise HTTPException(status_code=503, detail="Narration is temporarily unavailable.")

    return FileResponse(path, media_type="audio/mpeg")