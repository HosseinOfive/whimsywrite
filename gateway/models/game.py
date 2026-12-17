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


class TurnEntry(BaseModel):
    turn_id: str
    turn_number: int
    user_choice: str | None   # NULL for the opening turn
    story_segment: str


class GameDetail(BaseModel):
    id: str
    title: str
    genre: str
    status: Literal["active", "ended"]
    progress: int
    turn_count: int           # next valid submit is turn_count + 1 (same number as the 409 detail)
    turns: list[TurnEntry]    # oldest first
    choices: list[str]        # current options; [] when ended or before the opening turn
    ending_type: str | None
    ending_summary: str | None
    created_at: datetime