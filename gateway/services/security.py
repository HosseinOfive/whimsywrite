import datetime
import bcrypt
import jwt
from ..config import settings


def hash_password(password: str) -> str:
    salt = bcrypt.gensalt()
    hashed = bcrypt.hashpw(password.encode(), salt)
    return hashed.decode()


def verify_password(password: str, password_hash: str) -> bool:
    return bcrypt.checkpw(password.encode(), password_hash.encode())


def create_access_token(user_id: str, tier: str) -> str:
    expire = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(
        hours=settings.JWT_EXPIRY_HOURS
    )
    payload = {"sub": user_id, "tier": tier, "exp": expire}
    return jwt.encode(payload, settings.JWT_SECRET, algorithm="HS256")