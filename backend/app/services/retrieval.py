"""Hybrid vector + keyword retrieval service with page-number awareness and user isolation."""

import asyncio
import math
import re
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.chunk import Chunk
from app.models.document import Document, DocumentStatus
from app.services.embeddings import EmbeddingProvider, get_embedding_provider

_PAGE_REF_RE = re.compile(r"\b(?:page|pg|p\.?)\s*#?\s*(\d{1,4})\b", re.IGNORECASE)
_STOPWORDS = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "by", "do", "for", "from",
        "how", "i", "in", "is", "it", "me", "my", "of", "on", "or", "page",
        "pg", "please", "tell", "that", "the", "this", "to", "what", "when",
        "where", "which", "who", "why", "with", "you", "your", "about", "can",
    }
)


@dataclass(frozen=True)
class RetrievedChunk:
    """A retrieved document chunk with its document metadata and similarity score."""

    chunk_id: UUID
    document_id: UUID
    document_name: str
    page_number: int
    chunk_index: int
    content: str
    score: float


def _cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    """Compute cosine similarity between two equal-length vectors."""
    dot = sum(a * b for a, b in zip(vec_a, vec_b, strict=False))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def _extract_requested_pages(query: str) -> set[int]:
    """Extract explicit page numbers mentioned in the query (e.g., 'page 39', 'p. 12')."""
    return {int(m.group(1)) for m in _PAGE_REF_RE.finditer(query)}


def _keyword_overlap_score(query: str, content: str) -> float:
    """Compute fraction of meaningful query keywords present in chunk content."""
    tokens = {
        tok for tok in re.findall(r"[a-z0-9_]+", query.lower())
        if len(tok) > 1 and tok not in _STOPWORDS and not tok.isdigit()
    }
    if not tokens:
        return 0.0
    content_lower = content.lower()
    hits = sum(1 for tok in tokens if tok in content_lower)
    return hits / len(tokens)


def _hybrid_score(
    semantic_score: float,
    query: str,
    content: str,
    page_number: int,
    requested_pages: set[int],
) -> float:
    """Combine dense semantic similarity, keyword overlap, and explicit page match."""
    kw_score = _keyword_overlap_score(query, content)
    page_boost = 0.50 if page_number in requested_pages else 0.0
    return (0.70 * semantic_score) + (0.30 * kw_score) + page_boost


async def retrieve_relevant_chunks(
    session: AsyncSession,
    user_id: UUID,
    query: str,
    embedding_provider: EmbeddingProvider | None = None,
    top_k: int = 5,
    document_ids: list[UUID] | None = None,
    min_score: float = 0.0,
) -> list[RetrievedChunk]:
    """Retrieve the top-k most relevant chunks for a query, strictly scoped to `user_id`.

    Design choices:
    - Mandatory tenant filter: `Chunk.user_id == user_id` and `Document.user_id == user_id`
      are always applied at the SQL query level so a user can never retrieve another
      user's chunks, even if `document_ids` are supplied.
    - Hybrid re-ranking: combines dense cosine similarity (70%) with exact keyword
      overlap (30%) and explicit page-number boosting (e.g., 'page 39') so both
      natural-language questions and specific page/term lookups succeed reliably.
    """
    if top_k <= 0 or not query.strip():
        return []

    provider = embedding_provider or get_embedding_provider()
    query_vector = await asyncio.to_thread(provider.embed_query, query)
    requested_pages = _extract_requested_pages(query)
    dialect_name = session.bind.dialect.name if session.bind is not None else "postgresql"

    if dialect_name == "postgresql":
        distance_expr = Chunk.embedding.cosine_distance(query_vector)
        candidate_limit = max(top_k * 4, 25)
        stmt = (
            select(Chunk, Document.filename, distance_expr.label("distance"))
            .join(Document, Chunk.document_id == Document.id)
            .where(
                Chunk.user_id == user_id,
                Document.user_id == user_id,
                Document.status == DocumentStatus.READY,
            )
        )
        if document_ids:
            stmt = stmt.where(Chunk.document_id.in_(document_ids))
        stmt = stmt.order_by(distance_expr.asc()).limit(candidate_limit)
        rows = list((await session.execute(stmt)).all())

        # Also fetch chunks from explicitly requested pages so they are never missed
        seen_ids = {chunk.id for chunk, _, _ in rows}
        if requested_pages:
            page_stmt = (
                select(Chunk, Document.filename, distance_expr.label("distance"))
                .join(Document, Chunk.document_id == Document.id)
                .where(
                    Chunk.user_id == user_id,
                    Document.user_id == user_id,
                    Document.status == DocumentStatus.READY,
                    Chunk.page_number.in_(requested_pages),
                )
            )
            if document_ids:
                page_stmt = page_stmt.where(Chunk.document_id.in_(document_ids))
            for row in (await session.execute(page_stmt)).all():
                if row[0].id not in seen_ids:
                    rows.append(row)
                    seen_ids.add(row[0].id)

        scored: list[RetrievedChunk] = []
        for chunk, filename, distance in rows:
            sem_score = 1.0 - float(distance)
            final_score = _hybrid_score(
                sem_score, query, chunk.content, chunk.page_number, requested_pages
            )
            if sem_score >= min_score or chunk.page_number in requested_pages:
                scored.append(
                    RetrievedChunk(
                        chunk_id=chunk.id,
                        document_id=chunk.document_id,
                        document_name=filename,
                        page_number=chunk.page_number,
                        chunk_index=chunk.chunk_index,
                        content=chunk.content,
                        score=min(1.0, final_score),
                    )
                )
        scored.sort(key=lambda item: item.score, reverse=True)
        return scored[:top_k]

    # SQLite / non-PostgreSQL path
    stmt = (
        select(Chunk, Document.filename)
        .join(Document, Chunk.document_id == Document.id)
        .where(
            Chunk.user_id == user_id,
            Document.user_id == user_id,
            Document.status == DocumentStatus.READY,
        )
    )
    if document_ids:
        stmt = stmt.where(Chunk.document_id.in_(document_ids))

    rows = (await session.execute(stmt)).all()
    scored = []
    for chunk, filename in rows:
        sem_score = _cosine_similarity(query_vector, chunk.embedding)
        final_score = _hybrid_score(
            sem_score, query, chunk.content, chunk.page_number, requested_pages
        )
        if sem_score >= min_score or chunk.page_number in requested_pages:
            scored.append(
                RetrievedChunk(
                    chunk_id=chunk.id,
                    document_id=chunk.document_id,
                    document_name=filename,
                    page_number=chunk.page_number,
                    chunk_index=chunk.chunk_index,
                    content=chunk.content,
                    score=min(1.0, final_score),
                )
            )
    scored.sort(key=lambda item: item.score, reverse=True)
    return scored[:top_k]
