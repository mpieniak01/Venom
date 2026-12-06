"""Shared conversation history and public source values."""

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field

MAX_CHAT_MESSAGE_CHARS = 50_000
MAX_CHAT_HISTORY_CHARS = 50_000


class HistoryMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=MAX_CHAT_MESSAGE_CHARS)
    material_ids: list[str] = Field(default_factory=list, max_length=4)


@dataclass(frozen=True)
class NewsHeadline:
    url: str
    title: str
    published_at: str
