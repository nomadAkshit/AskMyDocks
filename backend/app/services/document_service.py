"""Document upload, validation, listing, and retrieval services."""

import uuid
from pathlib import Path
from uuid import UUID

from fastapi import HTTPException, UploadFile, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.document import Document, DocumentStatus

PDF_MAGIC_BYTES = b"%PDF-"
CHUNK_READ_SIZE = 1024 * 1024  # 1 MB
ALLOWED_EXTENSIONS = {".pdf", ".docx", ".xlsx", ".xlsm", ".csv", ".txt", ".md", ".json", ".log"}


def _sanitize_filename(filename: str | None) -> str:
    """Extract a safe basename for display and storage."""
    if not filename:
        return "document.pdf"
    return Path(filename).name


async def save_uploaded_pdf(
    session: AsyncSession,
    user_id: UUID,
    file: UploadFile,
) -> Document:
    """Validate an uploaded document (extension, magic bytes for PDF, <= max size) and persist."""
    settings = get_settings()
    filename = _sanitize_filename(file.filename)
    ext = Path(filename).suffix.lower()

    if ext not in ALLOWED_EXTENSIONS:
        supported = ", ".join(sorted(ALLOWED_EXTENSIONS))
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported file type '{ext or 'unknown'}'. Supported: {supported}",
        )

    doc_id = uuid.uuid4()
    user_dir = settings.upload_path / str(user_id)
    user_dir.mkdir(parents=True, exist_ok=True)
    target_path = user_dir / f"{doc_id}{ext}"

    total_bytes = 0
    first_chunk = True
    try:
        with target_path.open("wb") as out_file:
            while True:
                chunk = await file.read(CHUNK_READ_SIZE)
                if not chunk:
                    break
                if first_chunk:
                    if ext == ".pdf" and not chunk.startswith(PDF_MAGIC_BYTES):
                        raise HTTPException(
                            status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Uploaded file is not a valid PDF",
                        )
                    first_chunk = False
                total_bytes += len(chunk)
                if total_bytes > settings.max_file_size_bytes:
                    max_mb = settings.max_file_size_mb
                    raise HTTPException(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        detail=f"File exceeds maximum allowed size of {max_mb} MB",
                    )
                out_file.write(chunk)

        if total_bytes == 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Uploaded file is empty",
            )
    except Exception:
        if target_path.exists():
            target_path.unlink(missing_ok=True)
        raise
    finally:
        await file.close()

    document = Document(
        id=doc_id,
        user_id=user_id,
        filename=filename,
        file_path=str(target_path),
        status=DocumentStatus.PENDING,
    )
    session.add(document)
    await session.commit()
    await session.refresh(document)
    return document


async def list_user_documents(session: AsyncSession, user_id: UUID) -> list[Document]:
    """Return all documents belonging to the given user, newest first."""
    result = await session.execute(
        select(Document)
        .where(Document.user_id == user_id)
        .order_by(Document.created_at.desc())
    )
    return list(result.scalars().all())


async def get_user_document(
    session: AsyncSession,
    user_id: UUID,
    document_id: UUID,
) -> Document:
    """Return a single document owned by the user or raise 404."""
    result = await session.execute(
        select(Document).where(
            Document.id == document_id,
            Document.user_id == user_id,
        )
    )
    document = result.scalar_one_or_none()
    if document is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found",
        )
    return document


async def delete_user_document(
    session: AsyncSession,
    user_id: UUID,
    document_id: UUID,
) -> None:
    """Delete a user's document, cascading to its chunks/vectors and removing the PDF file."""
    document = await get_user_document(session, user_id, document_id)
    file_path = Path(document.file_path)
    await session.delete(document)
    await session.commit()
    if file_path.exists():
        file_path.unlink(missing_ok=True)
