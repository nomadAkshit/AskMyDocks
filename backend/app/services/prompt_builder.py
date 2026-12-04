"""Prompt construction and source citation formatting for grounded RAG answers."""

from typing import Any

from app.services.retrieval import RetrievedChunk

NOT_FOUND_RESPONSE = "I couldn't find this in your documents."

RAG_SYSTEM_PROMPT = (
    "You are AskMyDocs, a helpful and clear document assistant.\n"
    "Rules:\n"
    "1. Understand the user's intent even if their question is written in casual, "
    "short, or imperfect English.\n"
    "2. Answer using ONLY the provided Context Excerpts below. Explain the answer "
    "clearly in simple, natural English sentences.\n"
    "3. If the excerpts contain partial or related details, summarize what is present "
    "and cite [Source N] inline. Only if the excerpts contain nothing relevant at all, "
    f'reply with: "{NOT_FOUND_RESPONSE}"\n'
    "4. Always cite sources inline as [Source N] corresponding to the excerpt numbers."
)


def build_rag_prompt(question: str, chunks: list[RetrievedChunk]) -> tuple[str, str]:
    """Build the (system_prompt, user_prompt) pair for grounded RAG answering.

    Design choices:
    - Each chunk is labeled with an explicit `[Source N]`, document filename, and
      `Page X` header so the LLM can produce verifiable inline citations.
    - The system prompt enforces strict grounding and a deterministic fallback string
      (`NOT_FOUND_RESPONSE`) to prevent hallucination on unsupported questions.
    """
    context_blocks: list[str] = []
    for idx, chunk in enumerate(chunks, start=1):
        context_blocks.append(
            f"[Source {idx}] (Document: {chunk.document_name}, Page {chunk.page_number})\n"
            f"{chunk.content}"
        )

    context_text = "\n\n---\n\n".join(context_blocks)
    user_prompt = (
        f"Context Excerpts:\n{context_text}\n\n"
        f"Question: {question.strip()}\n\n"
        "Answer:"
    )
    return RAG_SYSTEM_PROMPT, user_prompt


def format_sources(
    chunks: list[RetrievedChunk],
    max_snippet_chars: int = 280,
) -> list[dict[str, Any]]:
    """Convert retrieved chunks into clean JSON-serializable citation objects."""
    sources: list[dict[str, Any]] = []
    for chunk in chunks:
        cleaned = " ".join(chunk.content.split())
        if len(cleaned) > max_snippet_chars:
            snippet = cleaned[: max_snippet_chars - 3].rstrip() + "..."
        else:
            snippet = cleaned
        sources.append(
            {
                "document_id": str(chunk.document_id),
                "document_name": chunk.document_name,
                "page_number": chunk.page_number,
                "snippet": snippet,
                "score": round(chunk.score, 4),
            }
        )
    return sources
