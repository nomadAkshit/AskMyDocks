"""Document request and response schemas."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.models.document import DocumentStatus


class DocumentResponse(BaseModel):
    """Public representation of an uploaded document."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    user_id: UUID
    filename: str
    status: DocumentStatus
    error_message: str | None = None
    page_count: int | None = None
    created_at: datetime


class DocumentListResponse(BaseModel):
    """List wrapper for user documents."""

    documents: list[DocumentResponse]
