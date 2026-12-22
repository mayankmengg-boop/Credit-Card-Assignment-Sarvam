"""Text embeddings. `openai` in normal runs; `fake` (deterministic, offline) for tests and key-less demos."""

import hashlib
import math
import re
from functools import lru_cache
from typing import Protocol

from openai import AsyncOpenAI

from app.core.config import get_settings
from app.core.errors import AppError
from app.models import EMBEDDING_DIM


class Embedder(Protocol):
    model_name: str

    async def embed(self, texts: list[str]) -> list[list[float]]: ...


class OpenAIEmbedder:
    def __init__(self, api_key: str, model: str) -> None:
        self._client = AsyncOpenAI(api_key=api_key)
        self.model_name = model

    async def embed(self, texts: list[str]) -> list[list[float]]:
        try:
            resp = await self._client.embeddings.create(model=self.model_name, input=texts)
        except Exception as exc:  # network / auth / rate limit
            raise AppError(502, "upstream_error", "Embedding service unavailable.") from exc
        return [d.embedding for d in sorted(resp.data, key=lambda d: d.index)]


_WORD = re.compile(r"[a-z0-9₹%]+")
_STOP = frozenset(
    [
        "a",
        "an",
        "the",
        "is",
        "are",
        "do",
        "does",
        "i",
        "my",
        "me",
        "can",
        "what",
        "how",
        "of",
        "to",
        "for",
        "on",
        "in",
        "and",
        "or",
        "with",
        "it",
        "be",
        "will",
    ]
)


class FakeEmbedder:
    """Hashed bag-of-words, L2-normalised. Cosine similarity ≈ word overlap; good enough for tests."""

    model_name = "fake-bow-v1"

    async def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._one(t) for t in texts]

    @staticmethod
    def _one(text: str) -> list[float]:
        vec = [0.0] * EMBEDDING_DIM
        for word in _WORD.findall(text.lower()):
            if word in _STOP:
                continue
            word = word.rstrip("s") if len(word) > 3 else word  # crude stemming
            h = int.from_bytes(hashlib.sha256(word.encode()).digest()[:8], "big")
            vec[h % EMBEDDING_DIM] += 1.0
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]


@lru_cache
def get_embedder() -> Embedder:
    s = get_settings()
    if s.embeddings_provider == "fake":
        return FakeEmbedder()
    if not s.openai_api_key:
        raise AppError(503, "service_unavailable", "OPENAI_API_KEY is not configured.")
    return OpenAIEmbedder(s.openai_api_key, s.openai_embedding_model)
