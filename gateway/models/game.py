from pydantic import BaseModel


class GameCreate(BaseModel):
    genre_id: str   # UUID of the chosen genre
    title: str      # the user's name for their story

class TurnSubmit(BaseModel):
    choice: str   # the user's pick. Empty string "" for the opening turn.