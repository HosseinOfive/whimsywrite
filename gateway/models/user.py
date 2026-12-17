from pydantic import BaseModel, EmailStr


class UserRegister(BaseModel):
    email: EmailStr
    password: str


class UserLogin(BaseModel):
    email: EmailStr
    password: str


class UserPublic(BaseModel):
    id: str
    email: str
    tier: str


class CurrentUserPublic(BaseModel):
    """What GET /auth/me returns. Deliberately NOT UserPublic: /me answers from the
    JWT's claims, which carry no email, and widening it would mean a DB read on a
    route whose whole job is to be cheap."""
    user_id: str
    tier: str