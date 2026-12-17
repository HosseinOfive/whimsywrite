from fastapi import APIRouter, HTTPException, Depends
from ..database import get_pool
from ..services.security import hash_password, verify_password, create_access_token
from ..models.user import UserRegister, UserLogin, UserPublic, CurrentUserPublic
from ..middleware.rbac import require_tier
from ..middleware.auth import get_current_user, CurrentUser
from fastapi import APIRouter, HTTPException, Depends, Response
from ..config import settings
from ..middleware.auth import get_current_user, CurrentUser, AUTH_COOKIE

router = APIRouter()



def _cookie_args() -> dict:
    # Shared by set and delete: a browser only deletes a cookie whose attributes match.
    return {"httponly": True, "secure": settings.COOKIE_SECURE, "samesite": "lax", "path": "/"}


@router.post("/login")
async def login(data: UserLogin, response: Response):
    pool = get_pool()
    async with pool.acquire() as conn:
        user = await conn.fetchrow(
            "SELECT id, password_hash, tier FROM users WHERE email = $1",
            data.email,
        )
    if not user or not verify_password(data.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid email or password.")
    token = create_access_token(user_id=str(user["id"]), tier=user["tier"])
    response.set_cookie(
        key=AUTH_COOKIE,
        value=token,
        max_age=settings.JWT_EXPIRY_HOURS * 3600,  # cookie dies with the token, not before or after
        **_cookie_args(),
    )
    return {"access_token": token, "token_type": "bearer"}


@router.post("/logout", status_code=204)
async def logout(response: Response):
    response.delete_cookie(key=AUTH_COOKIE, **_cookie_args())

@router.post("/register", response_model=UserPublic)
async def register(data: UserRegister):
    pool = get_pool()
    password_hash = hash_password(data.password)
    async with pool.acquire() as conn:
        existing = await conn.fetchrow("SELECT id FROM users WHERE email = $1", data.email)
        if existing:
            raise HTTPException(status_code=409, detail="Email already registered.")
        row = await conn.fetchrow(
            """
            INSERT INTO users (email, password_hash)
            VALUES ($1, $2)
            RETURNING id, email, tier
            """,
            data.email,
            password_hash,
        )
    return {"id": str(row["id"]), "email": row["email"], "tier": row["tier"]}




@router.get("/me", response_model=CurrentUserPublic)
async def me(current_user: CurrentUser = Depends(get_current_user)):
    return {"user_id": current_user.id, "tier": current_user.tier}



@router.get("/premium-test")
async def premium_test(current_user: CurrentUser = Depends(require_tier("premium"))):
    return {"message": "You have premium access", "tier": current_user.tier}