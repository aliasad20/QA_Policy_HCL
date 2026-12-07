"""Semantic search over the vector index, restricted to authorised documents."""
from __future__ import annotations

from src.ingestion.embedder import Embedder
from src.retrieval.access_filter import AccessScope
from src.storage.vector_store import VectorStore


def vector_search(question: str, scope: AccessScope, store: VectorStore, embedder: Embedder, k: int) -> list[tuple[str, float]]:
    """Return [(chunk_id, cosine similarity)], best first."""
    if not scope.documents:
        return []
    query_vector = embedder.embed([question])[0]
    return store.query(query_vector, k, scope.doc_ids)
