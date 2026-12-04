"""Paragraph-aware text chunking with token-budget targeting and overlap."""

import re
from dataclasses import dataclass

from app.services.pdf_parser import PageText

# Average English prose maps ~1 word to ~1.3 subword tokens.
WORDS_TO_TOKENS_RATIO = 1.3


@dataclass(frozen=True)
class TextChunk:
    """A single chunk of text tied to its source page and sequential index."""

    content: str
    page_number: int
    chunk_index: int


def estimate_tokens(text: str) -> int:
    """Estimate token count using whitespace word count scaled by 1.3.

    Using a fast, deterministic heuristic avoids coupling chunking to a specific
    LLM tokenizer while staying within ~10% of BPE token counts for English prose.
    """
    words = text.split()
    if not words:
        return 0
    return max(1, int(round(len(words) * WORDS_TO_TOKENS_RATIO)))


def _tail_words_for_overlap(text: str, overlap_tokens: int) -> str:
    """Return the trailing words of `text` approximating `overlap_tokens`."""
    if overlap_tokens <= 0:
        return ""
    words = text.split()
    target_words = max(1, int(overlap_tokens / WORDS_TO_TOKENS_RATIO))
    if len(words) <= target_words:
        return text
    return " ".join(words[-target_words:])


def _split_oversized_paragraph(
    paragraph: str,
    target_tokens: int,
    overlap_tokens: int,
) -> list[str]:
    """Split a single paragraph exceeding target_tokens on sentence or word boundaries."""
    sentences = re.split(r"(?<=[.!?])\s+", paragraph.strip())
    units: list[str] = []
    for sentence in sentences:
        if estimate_tokens(sentence) <= target_tokens:
            units.append(sentence)
        else:
            # Fall back to word-level slicing for very long unpunctuated blocks.
            words = sentence.split()
            max_words = max(1, int(target_tokens / WORDS_TO_TOKENS_RATIO))
            for i in range(0, len(words), max_words):
                units.append(" ".join(words[i : i + max_words]))

    chunks: list[str] = []
    current_parts: list[str] = []
    current_tokens = 0

    for unit in units:
        unit_tokens = estimate_tokens(unit)
        if current_parts and current_tokens + unit_tokens > target_tokens:
            chunk_text = " ".join(current_parts).strip()
            chunks.append(chunk_text)
            overlap = _tail_words_for_overlap(chunk_text, overlap_tokens)
            current_parts = [overlap, unit] if overlap else [unit]
            current_tokens = estimate_tokens(" ".join(current_parts))
        else:
            current_parts.append(unit)
            current_tokens += unit_tokens

    if current_parts:
        chunks.append(" ".join(current_parts).strip())
    return chunks


def chunk_pages(
    pages: list[PageText],
    target_tokens: int = 800,
    overlap_ratio: float = 0.15,
) -> list[TextChunk]:
    """Split extracted PDF pages into overlapping chunks while preferring paragraph boundaries.

    Design choices:
    - Page-scoped chunking: chunks never cross page boundaries so every retrieved
      chunk has an exact, unambiguous `page_number` for user-facing citations.
    - Paragraph-first merging: paragraphs (`\\n\\n`) are accumulated until adding the
      next paragraph would exceed `target_tokens` (~800 tokens by default), preserving
      semantic coherence. Oversized paragraphs fall back to sentence/word splits.
    - 15% overlap: the tail of each finalized chunk (~120 tokens) is prepended to the
      next chunk on the same page so facts near chunk boundaries remain retrievable.
    """
    if target_tokens <= 0:
        raise ValueError("target_tokens must be positive")
    if not (0.0 <= overlap_ratio < 0.5):
        raise ValueError("overlap_ratio must be in [0.0, 0.5)")

    overlap_tokens = int(target_tokens * overlap_ratio)
    all_chunks: list[TextChunk] = []
    chunk_index = 0

    for page in pages:
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n+", page.text) if p.strip()]
        if not paragraphs:
            continue

        current_paras: list[str] = []
        current_tokens = 0

        for para in paragraphs:
            para_tokens = estimate_tokens(para)

            if para_tokens > target_tokens:
                if current_paras:
                    chunk_text = "\n\n".join(current_paras).strip()
                    all_chunks.append(
                        TextChunk(
                            content=chunk_text,
                            page_number=page.page_number,
                            chunk_index=chunk_index,
                        )
                    )
                    chunk_index += 1
                    current_paras = []
                    current_tokens = 0

                for sub_chunk in _split_oversized_paragraph(para, target_tokens, overlap_tokens):
                    all_chunks.append(
                        TextChunk(
                            content=sub_chunk,
                            page_number=page.page_number,
                            chunk_index=chunk_index,
                        )
                    )
                    chunk_index += 1
                continue

            if current_paras and current_tokens + para_tokens > target_tokens:
                chunk_text = "\n\n".join(current_paras).strip()
                all_chunks.append(
                    TextChunk(
                        content=chunk_text,
                        page_number=page.page_number,
                        chunk_index=chunk_index,
                    )
                )
                chunk_index += 1

                overlap = _tail_words_for_overlap(chunk_text, overlap_tokens)
                current_paras = [overlap, para] if overlap else [para]
                current_tokens = estimate_tokens("\n\n".join(current_paras))
            else:
                current_paras.append(para)
                current_tokens += para_tokens

        if current_paras:
            chunk_text = "\n\n".join(current_paras).strip()
            all_chunks.append(
                TextChunk(
                    content=chunk_text,
                    page_number=page.page_number,
                    chunk_index=chunk_index,
                )
            )
            chunk_index += 1

    return all_chunks
