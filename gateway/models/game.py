from pydantic import BaseModel, Field
from datetime import datetime
from typing import Literal


class GameCreate(BaseModel):
    genre_id: str   # UUID of the chosen genre
    title: str      # the user's name for their story

class TurnSubmit(BaseModel):
    choice: str   # the user's pick. Empty string "" for the opening turn.
    turn_number : int = Field(ge=1)

class GameSummary(BaseModel):
    id: str
    title: str
    genre: str
    progress: int
    status: Literal["active", "ended"]
    created_at: datetime