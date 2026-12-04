"""Evaluate retrieval hit rate and latency across chunk sizes and top-k values."""

import json
import statistics
import time
from pathlib import Path

from app.services.chunker import chunk_pages
from app.services.embeddings import get_embedding_provider
from app.services.pdf_parser import PageText
from app.services.retrieval import _cosine_similarity

EVAL_FILE = Path(__file__).parent / "eval_questions.json"


def run_evaluation(
    chunk_sizes: tuple[int, ...] = (400, 800, 1200),
    top_k_values: tuple[int, ...] = (3, 5, 8),
) -> str:
    """Run retrieval evaluation and return a Markdown results table."""
    data = json.loads(EVAL_FILE.read_text(encoding="utf-8"))
    pages = [PageText(page_number=p["page_number"], text=p["text"]) for p in data["pages"]]
    questions = data["questions"]

    provider = get_embedding_provider()
    # Warm up model once before timing
    provider.embed_query("warmup")

    header = (
        "| Chunk Size (tokens) | Top-K | Chunks Indexed | "
        "Hit Rate (Recall@K) | MRR | Avg Latency (ms) |"
    )
    rows: list[str] = [
        header,
        "|---:|---:|---:|---:|---:|---:|",
    ]

    for chunk_size in chunk_sizes:
        chunks = chunk_pages(pages, target_tokens=chunk_size, overlap_ratio=0.15)
        chunk_vectors = provider.embed_documents([c.content for c in chunks])

        for top_k in top_k_values:
            hits = 0
            reciprocal_ranks: list[float] = []
            latencies_ms: list[float] = []

            for item in questions:
                expected_page = item["expected_page"]
                start = time.perf_counter()
                q_vec = provider.embed_query(item["question"])
                scored = [
                    (_cosine_similarity(q_vec, c_vec), chunk.page_number)
                    for chunk, c_vec in zip(chunks, chunk_vectors, strict=True)
                ]
                scored.sort(key=lambda x: x[0], reverse=True)
                top_pages = [page_num for _, page_num in scored[:top_k]]
                elapsed_ms = (time.perf_counter() - start) * 1000.0
                latencies_ms.append(elapsed_ms)

                if expected_page in top_pages:
                    hits += 1
                    rank = top_pages.index(expected_page) + 1
                    reciprocal_ranks.append(1.0 / rank)
                else:
                    reciprocal_ranks.append(0.0)

            hit_rate = (hits / len(questions)) * 100.0
            mrr = statistics.mean(reciprocal_ranks)
            avg_latency = statistics.mean(latencies_ms)
            rows.append(
                f"| {chunk_size} | {top_k} | {len(chunks)} | "
                f"{hit_rate:.1f}% | {mrr:.3f} | {avg_latency:.2f} |"
            )

    return "\n".join(rows)


if __name__ == "__main__":
    print(run_evaluation())
