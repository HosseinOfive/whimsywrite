import jwt
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from ..config import settings

AUTH_COOKIE = "sf2_token"

# auto_error=False: a missing header is no longer an automatic rejection,
# because the token may be in the cookie instead. We decide below.
bearer_scheme = HTTPBearer(auto_error=False)


class CurrentUser:
    def __init__(self, user_id: str, tier: str):
        self.id = user_id
        self.tier = tier


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(status_code=401, detail=detail, headers={"WWW-Authenticate": "Bearer"})


async def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> CurrentUser:
    # An explicit header wins over the ambient cookie: if a client went to the
    # trouble of sending a token, that's the identity it means to use.
    token = credentials.credentials if credentials else request.cookies.get(AUTH_COOKIE)
    if not token:
        raise _unauthorized("Not authenticated.")
    try:
        payload = jwt.decode(token, settings.JWT_SECRET, algorithms=["HS256"])
    except jwt.ExpiredSignatureError:
        raise _unauthorized("Token expired.")
    except jwt.InvalidTokenError:
        raise _unauthorized("Invalid token.")

    # A validly signed token missing claims was a KeyError (500) before. It's a bad token: 401.
    user_id, tier = payload.get("sub"), payload.get("tier")
    if not user_id or not tier:
        raise _unauthorized("Invalid token.")
    return CurrentUser(user_id=user_id, tier=tier)