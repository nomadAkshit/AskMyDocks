"""Phase 4 verification tests: conversations, SSE streaming, follow-up rewrite, and doc delete."""

from collections.abc import AsyncIterator
from pathlib import Path
from uuid import UUID

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.chunk import Chunk
from app.models.document import Document, DocumentStatus
from app.services import conversation_service
from app.services.embeddings import EmbeddingProvider
from app.services.llm import LLMProvider


class DummyEmbeddingProvider(EmbeddingProvider):
    @property
    def dimension(self) -> int:
        return 384

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self.embed_query(t) for t in texts]

    def embed_query(self, query: str) -> list[float]:
        vec = [0.0] * 384
        vec[0] = 1.0
        return vec


class RecordingLLMProvider(LLMProvider):
    def __init__(self) -> None:
        self.generate_calls: list[str] = []

    async def generate(self, system_prompt: str, user_prompt: str) -> str:
        self.generate_calls.append(user_prompt)
        return "What are the rate limits in AskMyDocs?"

    async def stream(self, system_prompt: str, user_prompt: str) -> AsyncIterator[str]:
        yield "AskMyDocs enforces "
        yield "30 requests per minute [Source 1]."


async def test_conversations_sse_followup_and_delete(
    client: AsyncClient,
    async_session: AsyncSession,
    monkeypatch,
) -> None:
    reg = await client.post(
        "/auth/register",
        json={"email": "chat@example.com", "password": "strongpassword123"},
    )
    token = reg.json()["access_token"]
    user_id = reg.json()["user"]["id"]
    headers = {"Authorization": f"Bearer {token}"}

    # Upload a PDF
    upload = await client.post(
        "/documents",
        headers=headers,
        files={"file": ("limits.pdf", b"%PDF-1.4\n%%EOF\n", "application/pdf")},
    )
    assert upload.status_code == 201
    doc_id = upload.json()["id"]

    # Mark document READY and attach a chunk directly
    doc = await async_session.get(Document, UUID(doc_id))
    assert doc is not None
    doc.status = DocumentStatus.READY
    doc.page_count = 1
    pdf_path = Path(doc.file_path)
    assert pdf_path.exists()

    emb = DummyEmbeddingProvider()
    llm = RecordingLLMProvider()
    async_session.add(
        Chunk(
            document_id=doc.id,
            user_id=doc.user_id,
            content="AskMyDocs enforces 30 requests per minute per user.",
            page_number=1,
            chunk_index=0,
            embedding=emb.embed_query("rate limits"),
        )
    )
    await async_session.commit()

    monkeypatch.setattr(conversation_service, "get_embedding_provider", lambda: emb)
    monkeypatch.setattr(conversation_service, "get_llm_provider", lambda: llm)

    # Create conversation
    convo_resp = await client.post("/conversations", headers=headers, json={"title": "Test Chat"})
    assert convo_resp.status_code == 201
    convo_id = convo_resp.json()["id"]

    # First question over SSE
    ask1 = await client.post(
        f"/conversations/{convo_id}/ask",
        headers=headers,
        json={"question": "What are the rate limits?"},
    )
    assert ask1.status_code == 200
    assert "event: sources" in ask1.text
    assert "event: token" in ask1.text
    assert "event: done" in ask1.text
    assert "30 requests per minute" in ask1.text
    # No prior history -> rewrite should NOT call llm.generate
    assert len(llm.generate_calls) == 0

    # Follow-up question -> rewrite SHOULD call llm.generate with prior history
    ask2 = await client.post(
        f"/conversations/{convo_id}/ask",
        headers=headers,
        json={"question": "What about for teams?"},
    )
    assert ask2.status_code == 200
    assert len(llm.generate_calls) == 1
    assert "What are the rate limits?" in llm.generate_calls[0]

    # Conversation detail should have 4 persisted messages
    detail = await client.get(f"/conversations/{convo_id}", headers=headers)
    assert detail.status_code == 200
    assert len(detail.json()["messages"]) == 4
    assert detail.json()["messages"][1]["sources"][0]["page_number"] == 1

    # Another user cannot access this conversation
    reg2 = await client.post(
        "/auth/register",
        json={"email": "other@example.com", "password": "strongpassword123"},
    )
    other_headers = {"Authorization": f"Bearer {reg2.json()['access_token']}"}
    forbidden = await client.get(f"/conversations/{convo_id}", headers=other_headers)
    assert forbidden.status_code == 404

    # Delete document cascades chunks and removes file
    del_resp = await client.delete(f"/documents/{doc_id}", headers=headers)
    assert del_resp.status_code == 204
    assert not pdf_path.exists()
    remaining_chunks = (
        await async_session.execute(select(Chunk).where(Chunk.document_id == doc.id))
    ).scalars().all()
    assert remaining_chunks == []
    assert user_id
