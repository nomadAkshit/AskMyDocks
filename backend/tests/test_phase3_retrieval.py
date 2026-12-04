"""Phase 3 verification tests: retrieval ranking, user isolation, prompting, and answering."""

import uuid
from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.chunk import Chunk
from app.models.document import Document, DocumentStatus
from app.models.user import User
from app.services.embeddings import EmbeddingProvider
from app.services.llm import LLMProvider
from app.services.prompt_builder import NOT_FOUND_RESPONSE, build_rag_prompt
from app.services.rag_service import answer_question
from app.services.retrieval import retrieve_relevant_chunks


class KeywordEmbeddingProvider(EmbeddingProvider):
    """Maps specific keywords to orthogonal basis vectors for deterministic similarity tests."""

    @property
    def dimension(self) -> int:
        return 384

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self.embed_query(t) for t in texts]

    def embed_query(self, query: str) -> list[float]:
        vec = [0.0] * 384
        lower = query.lower()
        if "postgres" in lower or "pgvector" in lower:
            vec[0] = 1.0
        if "celery" in lower or "redis" in lower:
            vec[1] = 1.0
        if "gemini" in lower:
            vec[2] = 1.0
        if sum(vec) == 0.0:
            vec[3] = 1.0
        return vec


class FakeLLMProvider(LLMProvider):
    """Deterministic LLM stub that echoes grounded context."""

    async def generate(self, system_prompt: str, user_prompt: str) -> str:
        if "pgvector" in user_prompt:
            return "PostgreSQL uses pgvector for similarity search [Source 1]."
        return NOT_FOUND_RESPONSE

    async def stream(self, system_prompt: str, user_prompt: str) -> AsyncIterator[str]:
        yield await self.generate(system_prompt, user_prompt)


async def _seed_two_users(
    session: AsyncSession,
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID]:
    user_a = uuid.uuid4()
    user_b = uuid.uuid4()
    doc_a = uuid.uuid4()
    doc_b = uuid.uuid4()

    session.add_all(
        [
            User(id=user_a, email="user_a@example.com", password_hash="h"),
            User(id=user_b, email="user_b@example.com", password_hash="h"),
            Document(
                id=doc_a,
                user_id=user_a,
                filename="architecture.pdf",
                file_path="/tmp/a.pdf",
                status=DocumentStatus.READY,
                page_count=2,
            ),
            Document(
                id=doc_b,
                user_id=user_b,
                filename="secret_b.pdf",
                file_path="/tmp/b.pdf",
                status=DocumentStatus.READY,
                page_count=1,
            ),
        ]
    )

    emb = KeywordEmbeddingProvider()
    chunks = [
        Chunk(
            document_id=doc_a,
            user_id=user_a,
            content="PostgreSQL with pgvector stores embeddings.",
            page_number=1,
            chunk_index=0,
            embedding=emb.embed_query("postgres pgvector"),
        ),
        Chunk(
            document_id=doc_a,
            user_id=user_a,
            content="Celery uses Redis as a message broker.",
            page_number=2,
            chunk_index=1,
            embedding=emb.embed_query("celery redis"),
        ),
        Chunk(
            document_id=doc_b,
            user_id=user_b,
            content="User B secret pgvector note.",
            page_number=1,
            chunk_index=0,
            embedding=emb.embed_query("postgres pgvector"),
        ),
    ]
    session.add_all(chunks)
    await session.commit()
    return user_a, user_b, doc_a, doc_b


async def test_retrieval_and_user_isolation(async_session: AsyncSession) -> None:
    user_a, _user_b, doc_a, doc_b = await _seed_two_users(async_session)
    emb = KeywordEmbeddingProvider()

    results = await retrieve_relevant_chunks(
        session=async_session,
        user_id=user_a,
        query="How does pgvector work?",
        embedding_provider=emb,
        top_k=5,
    )
    assert len(results) == 2
    assert results[0].document_name == "architecture.pdf"
    assert results[0].page_number == 1
    assert "pgvector" in results[0].content
    # User B's chunk must never appear
    assert all(r.document_id != doc_b for r in results)

    # Even if User A explicitly passes doc_b in document_ids, nothing is returned
    cross_tenant = await retrieve_relevant_chunks(
        session=async_session,
        user_id=user_a,
        query="pgvector",
        embedding_provider=emb,
        top_k=5,
        document_ids=[doc_b],
    )
    assert cross_tenant == []

    # Filtering by doc_a returns User A's chunks
    scoped = await retrieve_relevant_chunks(
        session=async_session,
        user_id=user_a,
        query="celery",
        embedding_provider=emb,
        top_k=1,
        document_ids=[doc_a],
    )
    assert len(scoped) == 1
    assert scoped[0].page_number == 2


async def test_prompt_building_and_answering(async_session: AsyncSession) -> None:
    user_a, _user_b, _doc_a, _doc_b = await _seed_two_users(async_session)
    emb = KeywordEmbeddingProvider()
    llm = FakeLLMProvider()

    # Empty retrieval (user with no documents) returns fallback without calling LLM
    empty_user = uuid.uuid4()
    answer_empty, sources_empty = await answer_question(
        session=async_session,
        user_id=empty_user,
        question="Anything?",
        embedding_provider=emb,
        llm_provider=llm,
    )
    assert answer_empty == NOT_FOUND_RESPONSE
    assert sources_empty == []

    # Grounded answer with sources
    answer, sources = await answer_question(
        session=async_session,
        user_id=user_a,
        question="What does PostgreSQL use?",
        embedding_provider=emb,
        llm_provider=llm,
    )
    assert "[Source 1]" in answer
    assert len(sources) == 2
    assert sources[0]["document_name"] == "architecture.pdf"
    assert sources[0]["page_number"] == 1

    # Verify prompt structure
    chunks = await retrieve_relevant_chunks(
        session=async_session,
        user_id=user_a,
        query="pgvector",
        embedding_provider=emb,
        top_k=1,
    )
    sys_p, usr_p = build_rag_prompt("What is pgvector?", chunks)
    assert NOT_FOUND_RESPONSE in sys_p
    assert "[Source 1]" in usr_p
    assert "Page 1" in usr_p


async def test_page_number_and_keyword_hybrid_retrieval(async_session: AsyncSession) -> None:
    user_id = uuid.uuid4()
    doc_id = uuid.uuid4()
    session_obj = [
        User(id=user_id, email="hybrid@example.com", password_hash="h"),
        Document(
            id=doc_id,
            user_id=user_id,
            filename="guide.pdf",
            file_path="/tmp/guide.pdf",
            status=DocumentStatus.READY,
            page_count=39,
        ),
    ]
    async_session.add_all(session_obj)
    emb = KeywordEmbeddingProvider()
    async_session.add_all(
        [
            Chunk(
                document_id=doc_id,
                user_id=user_id,
                content="Table of contents: 1. Overview ... 39. Isolation levels",
                page_number=3,
                chunk_index=0,
                embedding=emb.embed_query("postgres"),
            ),
            Chunk(
                document_id=doc_id,
                user_id=user_id,
                content="We use READ COMMITTED isolation level for order processing.",
                page_number=39,
                chunk_index=1,
                embedding=emb.embed_query("other"),
            ),
        ]
    )
    await async_session.commit()

    results = await retrieve_relevant_chunks(
        session=async_session,
        user_id=user_id,
        query="tell me about page 39 with What isolation level do you use",
        embedding_provider=emb,
        top_k=5,
    )
    assert results[0].page_number == 39
    assert "READ COMMITTED" in results[0].content
