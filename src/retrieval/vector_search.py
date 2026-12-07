"""Semantic search: embed the question with the same model used for the chunks, then ask the
vector index for the nearest chunks among those the caller may see."""
from __future__ import annotations

from collections.abc import Iterable

from src.ingestion.embedder import Embedder
from src.storage.vector_store import VectorHit, VectorStore


def vector_search(store: VectorStore, embedder: Embedder, query: str, levels: Iterable[str], k: int,
                  doc_ids: Iterable[str] | None = None) -> list[VectorHit]:
    levels = list(levels)
    if not levels or not query.strip():
        return []
    return store.query(embedder.embed([query])[0], k, levels, doc_ids)
