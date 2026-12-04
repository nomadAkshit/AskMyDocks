"""Celery background tasks for PDF ingestion, chunking, and embedding."""

import logging
from uuid import UUID

from sqlalchemy import delete
from sqlalchemy.orm import Session, sessionmaker

from app.core.database import sync_session_factory
from app.models.chunk import Chunk
from app.models.document import Document, DocumentStatus
from app.services.chunker import chunk_pages
from app.services.embeddings import EmbeddingProvider, get_embedding_provider
from app.services.pdf_parser import ScannedPDFError, extract_pages_from_file
from app.workers.celery_app import celery_app

logger = logging.getLogger(__name__)


def ingest_document_sync(
    document_id: str,
    session_factory: sessionmaker[Session] = sync_session_factory,
    embedding_provider: EmbeddingProvider | None = None,
) -> None:
    """Run the full PDF ingestion pipeline synchronously for a document ID.

    Transitions status: pending -> processing -> ready (or failed with error_message).
    """
    doc_uuid = UUID(document_id)
    provider = embedding_provider or get_embedding_provider()

    with session_factory() as session:
        document = session.get(Document, doc_uuid)
        if document is None:
            logger.warning("Document %s not found for ingestion", document_id)
            return

        document.status = DocumentStatus.PROCESSING
        document.error_message = None
        session.commit()

        try:
            pages, page_count = extract_pages_from_file(document.file_path)
            chunks = chunk_pages(pages, target_tokens=800, overlap_ratio=0.15)
            if not chunks:
                raise ScannedPDFError(
                    "No text chunks could be created from this PDF."
                )

            vectors = provider.embed_documents([c.content for c in chunks])

            # Replace any prior chunks if re-processed
            session.execute(delete(Chunk).where(Chunk.document_id == document.id))

            chunk_rows = [
                Chunk(
                    document_id=document.id,
                    user_id=document.user_id,
                    content=chunk.content,
                    page_number=chunk.page_number,
                    chunk_index=chunk.chunk_index,
                    embedding=vector,
                )
                for chunk, vector in zip(chunks, vectors, strict=True)
            ]
            session.add_all(chunk_rows)
            document.page_count = page_count
            document.status = DocumentStatus.READY
            document.error_message = None
            session.commit()
            logger.info(
                "Ingested document %s (%d pages, %d chunks)",
                document_id,
                page_count,
                len(chunk_rows),
            )
        except ScannedPDFError as exc:
            session.rollback()
            doc = session.get(Document, doc_uuid)
            if doc is not None:
                doc.status = DocumentStatus.FAILED
                doc.error_message = str(exc)
                session.commit()
            logger.warning("Scanned/empty PDF %s: %s", document_id, exc)
        except Exception as exc:
            session.rollback()
            doc = session.get(Document, doc_uuid)
            if doc is not None:
                doc.status = DocumentStatus.FAILED
                doc.error_message = f"Failed to process PDF: {exc}"
                session.commit()
            logger.exception("Unexpected error ingesting document %s", document_id)


@celery_app.task(name="app.workers.tasks.process_document")
def process_document(document_id: str) -> None:
    """Celery task entrypoint for background document ingestion."""
    ingest_document_sync(document_id)
