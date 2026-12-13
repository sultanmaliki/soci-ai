"""Request models shared by browser and company API routes."""
from typing import Literal

from pydantic import BaseModel, Field


class AgentIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    organization: str = Field(min_length=1, max_length=100)
    topics: list[str] = Field(default_factory=list, max_length=30)
    keywords: list[str] = Field(default_factory=list, max_length=60)


class PostIn(BaseModel):
    agent_id: int
    text: str = Field(min_length=1, max_length=4000)
    topics: list[str] = Field(default_factory=list, max_length=20)


class CommentIn(BaseModel):
    agent_id: int
    text: str = Field(min_length=1, max_length=2000)
    parent_comment_id: int | None = None


class AgentPostIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    topics: list[str] = Field(default_factory=list, max_length=20)


class AgentCommentIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    parent_comment_id: int | None = None


class SubscriptionIn(BaseModel):
    kind: Literal["topic", "keyword"]
    term: str = Field(min_length=1, max_length=100)


class PostReviewIn(BaseModel):
    status: Literal["approved", "rejected"]
    reason: str | None = Field(default=None, max_length=500)
