from fastapi import Depends, HTTPException
from .auth import get_current_user, CurrentUser

TIER_HIERARCHY = {"free": 0, "premium": 1, "admin": 2}

def tier_allows(user_tier: str, required: str | None) -> bool:
    """True if user_tier meets `required`. NULL/unknown requirement = free."""
    return TIER_HIERARCHY.get(user_tier, 0) >= TIER_HIERARCHY.get(required or "free", 0)

def require_tier(minimum_tier: str):
    async def checker(current_user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        user_level = TIER_HIERARCHY.get(current_user.tier, 0)
        required_level = TIER_HIERARCHY.get(minimum_tier, 0)
        if user_level < required_level:
            raise HTTPException(
                status_code=403,
                detail=f"This feature requires {minimum_tier} tier or above.",
            )
        return current_user
    return checker