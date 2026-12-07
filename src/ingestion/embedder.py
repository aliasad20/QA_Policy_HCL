"""Embedding models. The same instance embeds chunks at ingestion and questions at query time,
so both live in the same vector space.
"""
from __future__ import annotations

import hashlib
import threading
from typing import Protocol, Sequence

import numpy as np

from src.core.config import Settings
from src.core.text import content_tokens


class Embedder(Protocol):
    name: str
    dim: int

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        """Return an (n, dim) float32 array of L2-normalised vectors."""


class SentenceTransformerEmbedder:
    """all-MiniLM-L6-v2 by default: 384 dimensions, max 256 word pieces per input."""

    def __init__(self, model_name: str):
        self.name = model_name
        self._model = None
        self._lock = threading.Lock()

    def _load(self):
        if self._model is None:
            with self._lock:
                if self._model is None:
                    from sentence_transformers import SentenceTransformer

                    self._model = SentenceTransformer(self.name)
        return self._model

    @property
    def dim(self) -> int:
        return int(self._load().get_sentence_embedding_dimension())

    @property
    def max_seq_length(self) -> int:
        return int(self._load().max_seq_length)

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dim), dtype=np.float32)
        vectors = self._load().encode(
            list(texts),
            batch_size=32,
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        )
        return vectors.astype(np.float32)


class HashEmbedder:
    """Offline bag-of-words embedder (feature hashing). For unit tests only: no download,
    deterministic, lexical. It is not used for the evaluation or the demo."""

    def __init__(self, dim: int = 384):
        self.dim = dim
        self.name = f"hash-{dim}"

    def _bucket(self, feature: str) -> tuple[int, float]:
        digest = hashlib.blake2b(feature.encode(), digest_size=8).digest()
        value = int.from_bytes(digest, "little")
        return value % self.dim, 1.0 if (value >> 63) & 1 else -1.0

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        out = np.zeros((len(texts), self.dim), dtype=np.float32)
        for row, text in enumerate(texts):
            toks = content_tokens(text)
            for feature in toks + [f"{a}_{b}" for a, b in zip(toks, toks[1:])]:
                idx, sign = self._bucket(feature)
                out[row, idx] += sign
            norm = np.linalg.norm(out[row])
            if norm > 0:
                out[row] /= norm
        return out


_CACHE: dict[tuple[str, str], Embedder] = {}
_CACHE_LOCK = threading.Lock()


def build_embedder(settings: Settings) -> Embedder:
    """One instance per model per process, so the API, scripts and tests share loaded weights."""
    key = (settings.embedding_backend, settings.embedding_model)
    with _CACHE_LOCK:
        if key not in _CACHE:
            if settings.embedding_backend == "sentence-transformers":
                _CACHE[key] = SentenceTransformerEmbedder(settings.embedding_model)
            elif settings.embedding_backend == "hash":
                _CACHE[key] = HashEmbedder()
            else:
                raise ValueError(f"Unknown embedding_backend {settings.embedding_backend!r}")
        return _CACHE[key]
