"""Document upload and management API endpoints."""

import logging
import socket
from urllib.parse import urlparse
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, File, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_async_session
from app.core.rate_limit import enforce_rate_limit
from app.core.security import get_current_user
from app.models.user import User
from app.schemas.document import DocumentListResponse, DocumentResponse
from app.services.document_service import (
    delete_user_document,
    get_user_document,
    list_user_documents,
    save_uploaded_pdf,
)
from app.workers.tasks import ingest_document_sync, process_document

logger = logging.getLogger("askmydocs.documents")

router = APIRouter(prefix="/documents", tags=["documents"])


def _is_redis_reachable() -> bool:
    """Fast 150ms TCP check so local uploads never stall on Celery broker retries."""
    parsed = urlparse(get_settings().celery_broker_url)
    host = parsed.hostname or "localhost"
    port = parsed.port or 6379
    try:
        with socket.create_connection((host, port), timeout=0.15):
            return True
    except OSError:
        return False


@router.post(
    "",
    response_model=DocumentResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(enforce_rate_limit)],
)
async def upload_document(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_async_session),
) -> DocumentResponse:
    """Upload a PDF document (max 20 MB) for background ingestion."""
    document = await save_uploaded_pdf(session, current_user.id, file)
    if _is_redis_reachable():
        try:
            process_document.delay(str(document.id))
            return DocumentResponse.model_validate(document)
        except Exception as exc:
            logger.warning("Celery enqueue failed (%s); using BackgroundTasks", exc)

    background_tasks.add_task(ingest_document_sync, str(document.id))
    return DocumentResponse.model_validate(document)


@router.get("", response_model=DocumentListResponse)
async def get_documents(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_async_session),
) -> DocumentListResponse:
    """List all documents belonging to the authenticated user."""
    docs = await list_user_documents(session, current_user.id)
    return DocumentListResponse(documents=[DocumentResponse.model_validate(d) for d in docs])


@router.get("/{document_id}", response_model=DocumentResponse)
async def get_document(
    document_id: UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_async_session),
) -> DocumentResponse:
    """Fetch metadata and ingestion status for a single document."""
    doc = await get_user_document(session, current_user.id, document_id)
    return DocumentResponse.model_validate(doc)


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    document_id: UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_async_session),
) -> None:
    """Delete a document and all of its associated chunks and embeddings."""
    await delete_user_document(session, current_user.id, document_id)
