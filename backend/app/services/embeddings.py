"""Embedding provider interface and local sentence-transformers implementation."""

from abc import ABC, abstractmethod
from functools import lru_cache

from sentence_transformers import SentenceTransformer

from app.core.config import get_settings


class EmbeddingProvider(ABC):
    """Abstract interface for text embedding providers."""

    @property
    @abstractmethod
    def dimension(self) -> int:
        """Return the dimensionality of produced embedding vectors."""

    @abstractmethod
    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Embed a batch of document chunks into dense float vectors."""

    @abstractmethod
    def embed_query(self, query: str) -> list[float]:
        """Embed a single user query into a dense float vector."""


class SentenceTransformerProvider(EmbeddingProvider):
    """Local embedding provider backed by sentence-transformers."""

    def __init__(self, model_name: str, dimension: int) -> None:
        self._model_name = model_name
        self._dimension = dimension
        self._model: SentenceTransformer | None = None

    def _get_model(self) -> SentenceTransformer:
        if self._model is None:
            self._model = SentenceTransformer(self._model_name)
        return self._model

    @property
    def dimension(self) -> int:
        return self._dimension

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        model = self._get_model()
        vectors = model.encode(
            texts,
            batch_size=32,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
        return [vec.tolist() for vec in vectors]

    def embed_query(self, query: str) -> list[float]:
        model = self._get_model()
        vector = model.encode(
            query,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
        return vector.tolist()


@lru_cache
def get_embedding_provider() -> EmbeddingProvider:
    """Factory returning the configured EmbeddingProvider singleton."""
    settings = get_settings()
    if settings.embedding_provider == "sentence_transformers":
        return SentenceTransformerProvider(
            model_name=settings.embedding_model,
            dimension=settings.embedding_dimension,
        )
    raise ValueError(f"Unsupported embedding provider: {settings.embedding_provider}")
