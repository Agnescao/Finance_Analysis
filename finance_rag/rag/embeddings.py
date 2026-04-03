from __future__ import annotations

from dataclasses import dataclass
import os


EMBEDDING_DIMS = {
    "text-embedding-3-small": 1536,
    "text-embedding-3-large": 3072,
    "text-embedding-v3": 1024,
}


@dataclass(slots=True)
class OpenAIEmbeddingClient:
    model: str = "text-embedding-3-small"
    batch_size: int = 32
    api_key: str | None = None
    base_url: str | None = None
    dimension_override: int | None = None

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
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self.batch_size):
            batch = texts[start : start + self.batch_size]
            response = self._client.embeddings.create(model=self.model, input=batch)
            ordered = sorted(response.data, key=lambda item: item.index)
            vectors.extend([list(item.embedding) for item in ordered])
        return vectors
