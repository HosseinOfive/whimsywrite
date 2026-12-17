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
    turn_count: int           # the dashboard volume reads "turn 4 - 48%"
    status: Literal["active", "ended"]
    created_at: datetime


class GameCreated(BaseModel):
    """What POST /games/new returns. Only game_id is load-bearing (the client
    navigates to it); the rest spares the story page one fetch on arrival."""
    game_id: str              # NOT `id`: GameDetail uses `id`, and these are different shapes
    title: str
    genre: str
    progress: int
    status: Literal["active", "ended"]


class Genre(BaseModel):
    id: str
    name: str
    description: str | None   # the column is nullable
    tier_required: str
    locked: bool              # computed per request for THIS user's tier


class TurnResult(BaseModel):
    """One turn's outcome, from a live run or a replay. _turn_response builds both
    through the same shape on purpose: a client must not be able to tell which it got."""
    turn_id: str
    story_segment: str
    choices: list[str]        # [] when the story ended on this turn
    progress: int
    should_end: bool
    ending_type: str | None   # "progress_100" | "turn_limit"
    ending_summary: str | None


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