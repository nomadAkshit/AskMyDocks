"""Seed script creating a demo user and ingesting sample PDF documents."""

import uuid
from pathlib import Path

import pymupdf
from sqlalchemy import select

from app.core.config import get_settings
from app.core.database import sync_session_factory
from app.core.security import hash_password
from app.models.document import Document, DocumentStatus
from app.models.user import User
from app.workers.tasks import ingest_document_sync

SAMPLE_DOCS = {
    "askmydocs_architecture.pdf": [
        (
            "AskMyDocs Architecture Overview\n\n"
            "AskMyDocs is a Retrieval-Augmented Generation (RAG) web application built with "
            "FastAPI, PostgreSQL with pgvector, Celery, Redis, and Next.js. "
            "Uploaded PDFs are validated for type and a 20 MB maximum size before being queued "
            "to Celery workers for asynchronous ingestion."
        ),
        (
            "Embedding & Storage Pipeline\n\n"
            "Each PDF page is extracted with PyMuPDF and split into ~800-token chunks with 15% "
            "overlap, preferring paragraph boundaries. Chunks are embedded locally using "
            "sentence-transformers (all-MiniLM-L6-v2, 384 dimensions) and indexed in pgvector "
            "with an HNSW cosine index."
        ),
    ],
    "security_and_operations.pdf": [
        (
            "Authentication & Multi-Tenant Isolation\n\n"
            "Users authenticate with email and bcrypt-hashed passwords to receive a signed JWT "
            "access token. Every vector similarity query filters chunks by user_id at the SQL "
            "level so no user can ever retrieve another user's document chunks."
        ),
        (
            "Rate Limiting & Observability\n\n"
            "Per-user sliding-window rate limiting (default 30 requests per minute) protects "
            "upload and question-answering endpoints via Redis. All API responses include an "
            "X-Request-ID header and emit structured JSON logs."
        ),
    ],
}


def _write_sample_pdf(path: Path, pages: list[str]) -> None:
    doc = pymupdf.open()
    for text in pages:
        page = doc.new_page()
        page.insert_text((72, 72), text, fontsize=11)
    doc.save(path)
    doc.close()


def seed() -> None:
    """Create demo@askmydocs.dev and ingest sample PDFs if not already present."""
    settings = get_settings()
    demo_email = "demo@askmydocs.dev"
    demo_password = "DemoPass123!"

    with sync_session_factory() as session:
        user = session.execute(select(User).where(User.email == demo_email)).scalar_one_or_none()
        if user is None:
            user = User(email=demo_email, password_hash=hash_password(demo_password))
            session.add(user)
            session.commit()
            session.refresh(user)
            print(f"Created demo user: {demo_email} / {demo_password}")
        else:
            print(f"Demo user already exists: {demo_email}")

        user_dir = settings.upload_path / str(user.id)
        user_dir.mkdir(parents=True, exist_ok=True)

        for filename, pages in SAMPLE_DOCS.items():
            existing = session.execute(
                select(Document).where(Document.user_id == user.id, Document.filename == filename)
            ).scalar_one_or_none()
            if existing is not None:
                print(f"Document already exists: {filename} ({existing.status.value})")
                continue

            doc_id = uuid.uuid4()
            pdf_path = user_dir / f"{doc_id}.pdf"
            _write_sample_pdf(pdf_path, pages)

            doc = Document(
                id=doc_id,
                user_id=user.id,
                filename=filename,
                file_path=str(pdf_path),
                status=DocumentStatus.PENDING,
            )
            session.add(doc)
            session.commit()

            ingest_document_sync(str(doc_id))
            print(f"Ingested sample document: {filename}")


if __name__ == "__main__":
    seed()
