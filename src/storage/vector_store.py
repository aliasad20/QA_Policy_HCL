"""Vector index. Each vector carries only doc_id and visibility, which is all search filters on.

Access control is applied *inside* the similarity search (a `where` filter), not afterwards, so a
caller's top-k is drawn only from passages they are allowed to see.
"""
from __future__ import annotations

import os
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import NamedTuple, Protocol

import numpy as np

from src.core.config import Settings

os.environ.setdefault("ANONYMIZED_TELEMETRY", "False")


class VectorHit(NamedTuple):
    chunk_id: str
    score: float          # cosine similarity, higher is closer


class VectorStore(Protocol):
    def add(self, ids: Sequence[str], embeddings: np.ndarray, doc_id: str, visibility: str) -> None: ...

    def query(self, embedding: np.ndarray, k: int, levels: Iterable[str],
              doc_ids: Iterable[str] | None = None) -> list[VectorHit]: ...

    def delete_doc(self, doc_id: str) -> None: ...

    def count(self) -> int: ...


def _where(levels: list[str], doc_ids: list[str] | None) -> dict:
    clause: dict = {"visibility": {"$in": levels}}
    if doc_ids is not None:
        clause = {"$and": [clause, {"doc_id": {"$in": doc_ids}}]}
    return clause


class ChromaVectorStore:
    COLLECTION = "policy_chunks"

    def __init__(self, path: Path):
        import chromadb

        path.mkdir(parents=True, exist_ok=True)
        self._client = chromadb.PersistentClient(
            path=str(path), settings=chromadb.config.Settings(anonymized_telemetry=False))
        # Embeddings are computed by our own embedder, so no embedding function is attached.
        self._col = self._client.get_or_create_collection(
            self.COLLECTION, metadata={"hnsw:space": "cosine"}, embedding_function=None)

    def add(self, ids: Sequence[str], embeddings: np.ndarray, doc_id: str, visibility: str) -> None:
        if len(ids) == 0:
            return
        self._col.add(ids=list(ids), embeddings=embeddings.tolist(),
                      metadatas=[{"doc_id": doc_id, "visibility": visibility}] * len(ids))

    def query(self, embedding: np.ndarray, k: int, levels: Iterable[str],
              doc_ids: Iterable[str] | None = None) -> list[VectorHit]:
        levels = list(levels)
        doc_ids = list(doc_ids) if doc_ids is not None else None
        if not levels or (doc_ids is not None and not doc_ids) or self.count() == 0:
            return []
        result = self._col.query(query_embeddings=[embedding.tolist()], n_results=k,
                                 where=_where(levels, doc_ids), include=["distances"])
        return [VectorHit(cid, 1.0 - float(dist)) for cid, dist in zip(result["ids"][0], result["distances"][0])]

    def delete_doc(self, doc_id: str) -> None:
        self._col.delete(where={"doc_id": doc_id})

    def count(self) -> int:
        return self._col.count()


class InMemoryVectorStore:
    """Exact search over a numpy matrix. Used by unit tests; same filter semantics as Chroma."""

    def __init__(self):
        self._ids: list[str] = []
        self._vecs: list[np.ndarray] = []
        self._meta: list[tuple[str, str]] = []

    def add(self, ids: Sequence[str], embeddings: np.ndarray, doc_id: str, visibility: str) -> None:
        for cid, vec in zip(ids, embeddings):
            self._ids.append(cid)
            self._vecs.append(np.asarray(vec, dtype=np.float32))
            self._meta.append((doc_id, visibility))

    def query(self, embedding: np.ndarray, k: int, levels: Iterable[str],
              doc_ids: Iterable[str] | None = None) -> list[VectorHit]:
        allowed_levels = set(levels)
        allowed_docs = set(doc_ids) if doc_ids is not None else None
        rows = [i for i, (d, v) in enumerate(self._meta)
                if v in allowed_levels and (allowed_docs is None or d in allowed_docs)]
        if not rows:
            return []
        scores = np.stack([self._vecs[i] for i in rows]) @ np.asarray(embedding, dtype=np.float32)
        order = np.argsort(-scores)[:k]
        return [VectorHit(self._ids[rows[j]], float(scores[j])) for j in order]

    def delete_doc(self, doc_id: str) -> None:
        keep = [i for i, (d, _) in enumerate(self._meta) if d != doc_id]
        self._ids = [self._ids[i] for i in keep]
        self._vecs = [self._vecs[i] for i in keep]
        self._meta = [self._meta[i] for i in keep]

    def count(self) -> int:
        return len(self._ids)


def build_vector_store(settings: Settings) -> VectorStore:
    if settings.vector_backend == "chroma":
        return ChromaVectorStore(settings.chroma_dir)
    if settings.vector_backend == "memory":
        return InMemoryVectorStore()
    raise ValueError(f"Unknown vector_backend {settings.vector_backend!r}")
