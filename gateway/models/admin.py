from typing import Literal

from pydantic import BaseModel, Field

Tier = Literal["free", "premium", "admin"]


class LoreUpload(BaseModel):
    """One passage for the lore library. Mirrors knowledge_tools' LoreChunk, whose
    tier_required decides which readers the passage may ever be retrieved for."""
    text: str = Field(min_length=1)
    genre: str = Field(min_length=1)
    document_name: str = Field(min_length=1)
    tier_required: Tier = "free"


class LoreUploaded(BaseModel):
    document_name: str
    genre: str
    tier_required: Tier
