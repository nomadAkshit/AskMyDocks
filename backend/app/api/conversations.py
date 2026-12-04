"""Conversation and SSE question-answering API endpoints."""

from uuid import UUID

from fastapi import APIRouter, Depends, status
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_async_session
from app.core.rate_limit import enforce_rate_limit
from app.core.security import get_current_user
from app.models.user import User
from app.schemas.conversation import (
    AskRequest,
    ConversationCreateRequest,
    ConversationDetailResponse,
    ConversationListResponse,
    ConversationResponse,
)
from app.services.conversation_service import (
    create_conversation,
    get_user_conversation,
    list_user_conversations,
    stream_ask_conversation,
)

router = APIRouter(prefix="/conversations", tags=["conversations"])


@router.post("", response_model=ConversationResponse, status_code=status.HTTP_201_CREATED)
async def create_new_conversation(
    payload: ConversationCreateRequest | None = None,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_async_session),
) -> ConversationResponse:
    """Create a new chat conversation."""
    title = payload.title if payload is not None else "New Conversation"
    convo = await create_conversation(session, current_user.id, title=title)
    return ConversationResponse.model_validate(convo)


@router.get("", response_model=ConversationListResponse)
async def list_conversations(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_async_session),
) -> ConversationListResponse:
    """List all conversations belonging to the authenticated user."""
    convos = await list_user_conversations(session, current_user.id)
    return ConversationListResponse(
        conversations=[ConversationResponse.model_validate(c) for c in convos]
    )


@router.get("/{conversation_id}", response_model=ConversationDetailResponse)
async def get_conversation(
    conversation_id: UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_async_session),
) -> ConversationDetailResponse:
    """Fetch a single conversation and its full message history."""
    convo = await get_user_conversation(session, current_user.id, conversation_id)
    return ConversationDetailResponse.model_validate(convo)


@router.post("/{conversation_id}/ask", dependencies=[Depends(enforce_rate_limit)])
async def ask_in_conversation(
    conversation_id: UUID,
    payload: AskRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_async_session),
) -> StreamingResponse:
    """Ask a question in a conversation and stream the grounded answer over SSE."""
    return StreamingResponse(
        stream_ask_conversation(
            session=session,
            user_id=current_user.id,
            conversation_id=conversation_id,
            question=payload.question,
            document_ids=payload.document_ids,
            top_k=payload.top_k,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
