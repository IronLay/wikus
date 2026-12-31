import uuid
from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class CharacterOut(BaseModel):
    id: uuid.UUID
    slug: str
    name: str
    description: str
    avatar_url: Optional[str] = None
    first_message: str
    is_nsfw: bool
    is_public: bool

    model_config = {"from_attributes": True}


class SendMessageIn(BaseModel):
    character_slug: str = Field(..., min_length=1, max_length=64)
    text: str = Field(..., min_length=1, max_length=4000)


class SendMessageOut(BaseModel):
    reply: str
    character_slug: str
    remaining_today: int


class RegenerateIn(BaseModel):
    character_slug: str


class ResetIn(BaseModel):
    character_slug: str


class SessionInfoOut(BaseModel):
    session_id: uuid.UUID
    character_slug: str
    updated_at: datetime


class ErrorOut(BaseModel):
    detail: str
