"""Conversation and chat request/response schemas."""

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ConversationCreateRequest(BaseModel):
    """Payload to create a new conversation."""

    title: str = Field(default="New Conversation", min_length=1, max_length=255)


class SourceCitation(BaseModel):
    """Source citation attached to an assistant message."""

    document_id: str
    document_name: str
    page_number: int
    snippet: str
    score: float


class MessageResponse(BaseModel):
    """Serialized chat message."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    conversation_id: UUID
    role: str
    content: str
    sources: list[dict[str, Any]] | None = None
    created_at: datetime


class ConversationResponse(BaseModel):
    """Conversation summary without messages."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    user_id: UUID
    title: str
    created_at: datetime


class ConversationDetailResponse(ConversationResponse):
    """Conversation with its chronological message history."""

    messages: list[MessageResponse] = []


class ConversationListResponse(BaseModel):
    """List wrapper for user conversations."""

    conversations: list[ConversationResponse]


class AskRequest(BaseModel):
    """Payload for asking a question in a conversation."""

    question: str = Field(min_length=1, max_length=4000)
    document_ids: list[UUID] | None = None
    top_k: int = Field(default=8, ge=1, le=20)
