"""Embedding models.

Default: sentence-transformers `all-MiniLM-L6-v2` (384 dimensions), run locally.
Fallback: a deterministic hashing embedder that needs no model download, so the
prototype, the tests and the evaluation run fully offline. The hashing embedder is
lexical (it does not understand synonyms); hybrid retrieval with BM25 compensates, but
semantic quality is better with MiniLM. The index records which embedder built it and
refuses to be queried with a different one.
"""
from __future__ import annotations

import logging
import math
import zlib
from typing import Protocol, Sequence

import numpy as np

from src.core.config import Settings
from src.core.text import content_terms

log = logging.getLogger(__name__)


class Embedder(Protocol):
    name: str
    is_semantic: bool

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class HashingEmbedder:
    """Signed feature hashing of stemmed unigrams and bigrams, sub-linear TF, L2-normalised."""

    is_semantic = False

    def __init__(self, dim: int = 768):
        self.dim = dim
        self.name = f"hashing-{dim}"

    def _vector(self, text: str) -> np.ndarray:
        terms = content_terms(text)
        features = terms + [f"{a}_{b}" for a, b in zip(terms, terms[1:])]
        counts: dict[str, int] = {}
        for feature in features:
            counts[feature] = counts.get(feature, 0) + 1
        vector = np.zeros(self.dim, dtype=np.float32)
        for feature, count in counts.items():
            digest = zlib.crc32(feature.encode("utf-8"))
            sign = 1.0 if (digest >> 31) & 1 == 0 else -1.0
            weight = (1.0 + math.log(count)) * (0.6 if "_" in feature else 1.0)
            vector[digest % self.dim] += sign * weight
        norm = float(np.linalg.norm(vector))
        return vector / norm if norm else vector

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._vector(t).tolist() for t in texts]


class SentenceTransformerEmbedder:
    is_semantic = True

    def __init__(self, model_name: str):
        from sentence_transformers import SentenceTransformer  # imported lazily: heavy dependency

        self._model = SentenceTransformer(model_name)
        self.name = model_name

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        vectors = self._model.encode(list(texts), normalize_embeddings=True, show_progress_bar=False)
        return [v.tolist() for v in vectors]


def get_embedder(settings: Settings) -> Embedder:
    provider = settings.embedding_provider.lower()
    if provider == "hashing":
        return HashingEmbedder()
    try:
        return SentenceTransformerEmbedder(settings.embedding_model)
    except Exception as exc:  # missing package, or the model cannot be downloaded
        if provider in ("sentence-transformers", "sentence_transformers", "st"):
            raise RuntimeError(f"Could not load embedding model '{settings.embedding_model}': {exc}") from exc
        log.warning("Could not load %s (%s); using the offline hashing embedder.", settings.embedding_model, exc)
        return HashingEmbedder()
