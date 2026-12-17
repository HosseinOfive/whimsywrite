# gateway/routers/genres.py
"""Genre catalogue for the new-game picker."""
from fastapi import APIRouter, Depends
from gateway.database import get_pool
from gateway.middleware.auth import get_current_user, CurrentUser
from gateway.middleware.rbac import tier_allows
from gateway.models.game import Genre

router = APIRouter()


@router.get("", response_model=list[Genre])
async def list_genres(current_user: CurrentUser = Depends(get_current_user)):
    """
    Every genre, with `locked` computed for THIS user's tier.
    Locked genres are shown, not hidden: the UI can explain the upgrade,
    and create_game enforces the same rule server-side.
    """
    async with get_pool().acquire() as conn:
        rows = await conn.fetch(
            "SELECT id, name, description, tier_required FROM genres ORDER BY name"
        )
    genres = [
        {
            "id": str(r["id"]),
            "name": r["name"],
            "description": r["description"],
            "tier_required": r["tier_required"] or "free",
            "locked": not tier_allows(current_user.tier, r["tier_required"]),
        }
        for r in rows
    ]
    # Playable first, then locked; alphabetical within each group.
    genres.sort(key=lambda g: (g["locked"], g["name"]))
    return genres