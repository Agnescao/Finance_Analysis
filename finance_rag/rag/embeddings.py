from __future__ import annotations

from dataclasses import dataclass, field
import logging
import os
import time


LOGGER = logging.getLogger(__name__)

EMBEDDING_DIMS = {
    "text-embedding-3-small": 1536,
    "text-embedding-3-large": 3072,
    "text-embedding-v3": 1024,
}


@dataclass(slots=True)
class OpenAIEmbeddingClient:
    model: str = "text-embedding-3-small"
    batch_size: int = 10
    api_key: str | None = None
    base_url: str | None = None
    dimension_override: int | None = None
    _client: object = field(init=False, repr=False)

    def __post_init__(self) -> None:
        try:
            from openai import OpenAI
        except ImportError as exc:
            raise RuntimeError("The `openai` package is required for semantic embeddings.") from exc
        api_key = self.api_key or os.getenv("FINANCE_RAG_EMBED_API_KEY") or os.getenv("OPENAI_API_KEY")
        if not api_key:
            raise RuntimeError("OPENAI_API_KEY is required for semantic embeddings.")
        base_url = self.base_url or os.getenv("FINANCE_RAG_EMBED_BASE_URL") or None
        self._client = OpenAI(api_key=api_key, base_url=base_url)

    @property
    def dimension(self) -> int:
        if self.dimension_override:
            return self.dimension_override
        return EMBEDDING_DIMS.get(self.model, 1536)

    def embed_query(self, text: str) -> list[float]:
        return self.embed_texts([text])[0]

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        started_at = time.perf_counter()
        LOGGER.info(
            "Embedding request model=%s text_count=%s batch_size=%s",
            self.model,
            len(texts),
            self.batch_size,
        )
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self.batch_size):
            batch = texts[start : start + self.batch_size]
            batch_started_at = time.perf_counter()
            response = self._client.embeddings.create(model=self.model, input=batch)
            ordered = sorted(response.data, key=lambda item: item.index)
            vectors.extend([list(item.embedding) for item in ordered])
            LOGGER.info(
                "Embedding batch finished model=%s batch_count=%s elapsed_ms=%s",
                self.model,
                len(batch),
                int((time.perf_counter() - batch_started_at) * 1000),
            )
        LOGGER.info(
            "Embedding request finished model=%s vector_count=%s elapsed_ms=%s",
            self.model,
            len(vectors),
            int((time.perf_counter() - started_at) * 1000),
        )
        return vectors
