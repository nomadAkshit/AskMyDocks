"""High-level RAG orchestration combining retrieval, prompt building, and LLM generation."""

from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.services.embeddings import EmbeddingProvider
from app.services.llm import LLMProvider, get_llm_provider
from app.services.prompt_builder import NOT_FOUND_RESPONSE, build_rag_prompt, format_sources
from app.services.retrieval import retrieve_relevant_chunks


async def answer_question(
    session: AsyncSession,
    user_id: UUID,
    question: str,
    top_k: int = 5,
    document_ids: list[UUID] | None = None,
    embedding_provider: EmbeddingProvider | None = None,
    llm_provider: LLMProvider | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    """Retrieve relevant chunks and generate a grounded answer with citations."""
    chunks = await retrieve_relevant_chunks(
        session=session,
        user_id=user_id,
        query=question,
        embedding_provider=embedding_provider,
        top_k=top_k,
        document_ids=document_ids,
    )
    if not chunks:
        return NOT_FOUND_RESPONSE, []

    system_prompt, user_prompt = build_rag_prompt(question, chunks)
    llm = llm_provider or get_llm_provider()
    answer = await llm.generate(system_prompt, user_prompt)
    if not answer:
        answer = NOT_FOUND_RESPONSE

    sources = format_sources(chunks)
    return answer, sources
