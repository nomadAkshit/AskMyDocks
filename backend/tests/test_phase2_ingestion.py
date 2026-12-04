"""Phase 2 verification tests: PDF extraction, chunking, scanned PDF detection, and ingestion."""

import uuid
from pathlib import Path

import pymupdf
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.database import Base
from app.models.chunk import Chunk
from app.models.document import Document, DocumentStatus
from app.models.user import User
from app.services.chunker import chunk_pages, estimate_tokens
from app.services.embeddings import EmbeddingProvider
from app.services.pdf_parser import PageText, ScannedPDFError, extract_pages_from_pdf
from app.workers.tasks import ingest_document_sync


class FakeEmbeddingProvider(EmbeddingProvider):
    """Deterministic lightweight embedding provider for fast unit tests."""

    @property
    def dimension(self) -> int:
        return 384

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self.embed_query(t) for t in texts]

    def embed_query(self, query: str) -> list[float]:
        seed = float(sum(ord(c) for c in query) % 97) / 100.0
        return [seed] * 384


def _create_pdf(path: Path, pages_text: list[str]) -> None:
    doc = pymupdf.open()
    for text in pages_text:
        page = doc.new_page()
        if text:
            page.insert_text((72, 72), text)
    doc.save(path)
    doc.close()


def test_chunk_pages_respects_paragraphs_and_overlap() -> None:
    para1 = " ".join(["alpha"] * 450)
    para2 = " ".join(["beta"] * 450)
    page = PageText(page_number=1, text=f"{para1}\n\n{para2}")

    chunks = chunk_pages([page], target_tokens=800, overlap_ratio=0.15)
    assert len(chunks) == 2
    assert chunks[0].page_number == 1
    assert chunks[0].chunk_index == 0
    assert chunks[1].page_number == 1
    assert chunks[1].chunk_index == 1
    # Second chunk should carry over overlap words from para1 + para2
    assert "alpha" in chunks[1].content
    assert "beta" in chunks[1].content
    assert estimate_tokens(chunks[0].content) <= 800


def test_extract_pages_and_scanned_detection(tmp_path: Path) -> None:
    text_pdf = tmp_path / "text.pdf"
    _create_pdf(text_pdf, ["First page content about RAG.", "Second page content about vectors."])

    pages, page_count = extract_pages_from_pdf(text_pdf)
    assert page_count == 2
    assert len(pages) == 2
    assert pages[0].page_number == 1
    assert "RAG" in pages[0].text

    scanned_pdf = tmp_path / "scanned.pdf"
    _create_pdf(scanned_pdf, ["", "   "])
    try:
        extract_pages_from_pdf(scanned_pdf)
        raise AssertionError("Expected ScannedPDFError")
    except ScannedPDFError as exc:
        assert "scanned" in str(exc).lower()


def test_ingest_document_sync_ready_and_failed(tmp_path: Path) -> None:
    db_path = tmp_path / "sync_test.db"
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    sync_factory = sessionmaker(bind=engine, class_=Session, expire_on_commit=False)

    valid_pdf = tmp_path / "valid.pdf"
    _create_pdf(valid_pdf, ["AskMyDocs lets you query PDFs with citations on page one."])

    scanned_pdf = tmp_path / "empty.pdf"
    _create_pdf(scanned_pdf, [""])

    user_id = uuid.uuid4()
    valid_doc_id = uuid.uuid4()
    scanned_doc_id = uuid.uuid4()

    with sync_factory() as session:
        session.add(User(id=user_id, email="worker@example.com", password_hash="hash"))
        session.add(
            Document(
                id=valid_doc_id,
                user_id=user_id,
                filename="valid.pdf",
                file_path=str(valid_pdf),
                status=DocumentStatus.PENDING,
            )
        )
        session.add(
            Document(
                id=scanned_doc_id,
                user_id=user_id,
                filename="empty.pdf",
                file_path=str(scanned_pdf),
                status=DocumentStatus.PENDING,
            )
        )
        session.commit()

    provider = FakeEmbeddingProvider()
    ingest_document_sync(
        str(valid_doc_id),
        session_factory=sync_factory,
        embedding_provider=provider,
    )
    ingest_document_sync(
        str(scanned_doc_id), session_factory=sync_factory, embedding_provider=provider
    )

    with sync_factory() as session:
        ready_doc = session.get(Document, valid_doc_id)
        assert ready_doc is not None
        assert ready_doc.status == DocumentStatus.READY
        assert ready_doc.page_count == 1
        chunks = (
            session.execute(select(Chunk).where(Chunk.document_id == valid_doc_id)).scalars().all()
        )
        assert len(chunks) >= 1
        assert chunks[0].page_number == 1
        assert len(chunks[0].embedding) == 384

        failed_doc = session.get(Document, scanned_doc_id)
        assert failed_doc is not None
        assert failed_doc.status == DocumentStatus.FAILED
        assert failed_doc.error_message is not None
        assert "scanned" in failed_doc.error_message.lower()

    engine.dispose()
