"""Vector index (ChromaDB, cosine distance).

Embeddings are computed by our own embedder and passed in, so the index never calls an
external embedding service. Queries carry a `doc_id IN (...)` filter built from the
caller's authorised documents: unauthorised passages are excluded inside the database
query, not filtered out afterwards.
"""
from __future__ import annotations

from pathlib import Path
from typing import Sequence

import chromadb

COLLECTION = "policy_chunks"


class VectorStore:
    def __init__(self, path: Path):
        Path(path).mkdir(parents=True, exist_ok=True)
        self._client = chromadb.PersistentClient(path=str(path), settings=chromadb.Settings(anonymized_telemetry=False))
        self._collection = self._client.get_or_create_collection(
            COLLECTION, metadata={"hnsw:space": "cosine"}, embedding_function=None
        )

    def add(self, chunk_ids: Sequence[str], embeddings: Sequence[Sequence[float]], doc_id: str, visibility: str) -> None:
        if not chunk_ids:
            return
        self._collection.upsert(
            ids=list(chunk_ids),
            embeddings=[list(map(float, e)) for e in embeddings],
            metadatas=[{"doc_id": doc_id, "visibility": visibility} for _ in chunk_ids],
        )

    def delete_document(self, doc_id: str) -> None:
        self._collection.delete(where={"doc_id": doc_id})

    def clear(self) -> None:
        self._client.delete_collection(COLLECTION)
        self._collection = self._client.get_or_create_collection(
            COLLECTION, metadata={"hnsw:space": "cosine"}, embedding_function=None
        )

    def count(self) -> int:
        return self._collection.count()

    def query(self, embedding: Sequence[float], k: int, allowed_doc_ids: Sequence[str]) -> list[tuple[str, float]]:
        """Return [(chunk_id, cosine similarity)] restricted to `allowed_doc_ids`."""
        allowed = list(allowed_doc_ids)
        if not allowed or self._collection.count() == 0:
            return []
        result = self._collection.query(
            query_embeddings=[list(map(float, embedding))],
            n_results=min(k, self._collection.count()),
            where={"doc_id": {"$in": allowed}},
            include=["distances"],
        )
        ids = result["ids"][0]
        distances = result["distances"][0]
        return [(cid, 1.0 - float(dist)) for cid, dist in zip(ids, distances)]
