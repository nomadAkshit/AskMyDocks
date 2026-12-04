"""Conversation persistence and SSE streaming RAG chat service."""

import json
import re
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.conversation import Conversation, Message
from app.services.embeddings import EmbeddingProvider, get_embedding_provider
from app.services.llm import LLMError, LLMProvider, get_llm_provider
from app.services.prompt_builder import NOT_FOUND_RESPONSE, build_rag_prompt, format_sources
from app.services.query_rewriter import rewrite_followup_question
from app.services.retrieval import retrieve_relevant_chunks

_GREETING_RE = re.compile(
    r"^\s*(hi|hello|hey|good morning|good afternoon|good evening|thanks|thank you|ok|okay)\W*$",
    re.IGNORECASE,
)


def _sse_event(event: str, data: dict[str, Any]) -> str:
    """Format a Server-Sent Event frame."""
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


async def create_conversation(
    session: AsyncSession,
    user_id: UUID,
    title: str = "New Conversation",
) -> Conversation:
    """Create and persist a new conversation for the user."""
    convo = Conversation(user_id=user_id, title=title.strip() or "New Conversation")
    session.add(convo)
    await session.commit()
    await session.refresh(convo)
    return convo


async def list_user_conversations(session: AsyncSession, user_id: UUID) -> list[Conversation]:
    """List all conversations owned by the user, newest first."""
    result = await session.execute(
        select(Conversation)
        .where(Conversation.user_id == user_id)
        .order_by(Conversation.created_at.desc())
    )
    return list(result.scalars().all())


async def get_user_conversation(
    session: AsyncSession,
    user_id: UUID,
    conversation_id: UUID,
) -> Conversation:
    """Fetch a conversation with its messages, enforcing user ownership."""
    result = await session.execute(
        select(Conversation)
        .options(selectinload(Conversation.messages))
        .where(Conversation.id == conversation_id, Conversation.user_id == user_id)
    )
    convo = result.scalar_one_or_none()
    if convo is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found",
        )
    return convo


async def stream_ask_conversation(
    session: AsyncSession,
    user_id: UUID,
    conversation_id: UUID,
    question: str,
    document_ids: list[UUID] | None = None,
    top_k: int = 5,
    embedding_provider: EmbeddingProvider | None = None,
    llm_provider: LLMProvider | None = None,
) -> AsyncIterator[str]:
    """Run follow-up rewriting, retrieval, and SSE-streamed generation with persistence."""
    convo = await get_user_conversation(session, user_id, conversation_id)
    prior_messages = list(convo.messages)

    # Update default title from the first user question
    if not prior_messages and convo.title == "New Conversation":
        trimmed = " ".join(question.strip().split())
        convo.title = trimmed[:80] + ("..." if len(trimmed) > 80 else "")

    user_msg = Message(
        conversation_id=convo.id,
        role="user",
        content=question.strip(),
        sources=None,
    )
    session.add(user_msg)
    await session.commit()
    await session.refresh(user_msg)

    if _GREETING_RE.match(question):
        greeting_reply = (
            "Hello! Ask me any question about your uploaded documents — for example, "
            "\"Summarize page 5\" or \"What does the document say about isolation levels?\"."
        )
        assistant_msg = Message(
            conversation_id=convo.id,
            role="assistant",
            content=greeting_reply,
            sources=[],
        )
        session.add(assistant_msg)
        await session.commit()
        await session.refresh(assistant_msg)
        yield _sse_event("sources", {"sources": [], "standalone_query": question.strip()})
        yield _sse_event("token", {"text": greeting_reply})
        yield _sse_event("done", {"message_id": str(assistant_msg.id), "sources": []})
        return

    emb = embedding_provider or get_embedding_provider()
    llm = llm_provider or get_llm_provider()

    standalone_query = await rewrite_followup_question(
        question=question,
        recent_messages=prior_messages,
        llm_provider=llm,
    )

    chunks = await retrieve_relevant_chunks(
        session=session,
        user_id=user_id,
        query=standalone_query,
        embedding_provider=emb,
        top_k=top_k,
        document_ids=document_ids,
    )
    sources = format_sources(chunks)
    yield _sse_event("sources", {"sources": sources, "standalone_query": standalone_query})

    if not chunks:
        assistant_msg = Message(
            conversation_id=convo.id,
            role="assistant",
            content=NOT_FOUND_RESPONSE,
            sources=[],
        )
        session.add(assistant_msg)
        await session.commit()
        await session.refresh(assistant_msg)
        yield _sse_event("token", {"text": NOT_FOUND_RESPONSE})
        yield _sse_event("done", {"message_id": str(assistant_msg.id), "sources": []})
        return

    system_prompt, user_prompt = build_rag_prompt(question, chunks)
    collected_tokens: list[str] = []

    try:
        async for token in llm.stream(system_prompt, user_prompt):
            collected_tokens.append(token)
            yield _sse_event("token", {"text": token})
    except LLMError as exc:
        error_text = f"Sorry, I encountered an error generating the answer: {exc}"
        assistant_msg = Message(
            conversation_id=convo.id,
            role="assistant",
            content=error_text,
            sources=sources,
        )
        session.add(assistant_msg)
        await session.commit()
        await session.refresh(assistant_msg)
        yield _sse_event("error", {"detail": str(exc)})
        yield _sse_event("done", {"message_id": str(assistant_msg.id), "sources": sources})
        return

    full_answer = "".join(collected_tokens).strip() or NOT_FOUND_RESPONSE
    assistant_msg = Message(
        conversation_id=convo.id,
        role="assistant",
        content=full_answer,
        sources=sources,
    )
    session.add(assistant_msg)
    await session.commit()
    await session.refresh(assistant_msg)

    yield _sse_event("done", {"message_id": str(assistant_msg.id), "sources": sources})
