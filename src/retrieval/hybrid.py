"""Hybrid retrieval: fuse the semantic and keyword rankings with Reciprocal Rank Fusion.

RRF only uses ranks, so the two score scales (cosine similarity and BM25) never have to
be calibrated against each other:  score(d) = sum over rankings of 1 / (k + rank(d)).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from src.core.config import Settings
from src.ingestion.embedder import Embedder
from src.retrieval.access_filter import AccessScope
from src.retrieval.keyword_search import KeywordIndex, keyword_search
from src.retrieval.vector_search import vector_search
from src.schemas.document import Chunk, DocumentMetadata
from src.storage.registry import Registry
from src.storage.vector_store import VectorStore


@dataclass
class Passage:
    """A retrieved chunk with its document metadata and every score computed along the way."""

    chunk: Chunk
    doc: DocumentMetadata
    cosine: float | None = None
    bm25: float | None = None
    rrf: float = 0.0
    coverage: float = 0.0          # IDF-weighted share of the question's terms found in the passage
    relevance: float = 0.0         # final rerank score in [0, 1]
    missing_terms: list[str] = field(default_factory=list)
    dropped_reason: str | None = None
    requested: bool = False        # the user explicitly asked for this (non-current) version
    used: bool = False             # cited in the final answer

    @property
    def chunk_id(self) -> str:
        return self.chunk.chunk_id


def reciprocal_rank_fusion(rankings: list[list[str]], k: int = 60) -> dict[str, float]:
    scores: dict[str, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking, start=1):
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + rank)
    return scores


def hybrid_search(question: str, scope: AccessScope, registry: Registry, store: VectorStore, embedder: Embedder,
                  keyword_index: KeywordIndex, settings: Settings) -> list[Passage]:
    semantic = vector_search(question, scope, store, embedder, settings.top_k_vector)
    keyword = keyword_search(question, keyword_index, settings.top_k_keyword)
    fused = reciprocal_rank_fusion([[cid for cid, _ in semantic], [cid for cid, _ in keyword]], settings.rrf_k)
    cosine, bm25 = dict(semantic), dict(keyword)
    chunks = registry.get_chunks(fused)
    passages: list[Passage] = []
    for chunk_id, score in sorted(fused.items(), key=lambda kv: kv[1], reverse=True):
        chunk = chunks.get(chunk_id)
        # Defence in depth: both searches are already scoped, but never trust a single layer.
        if chunk is None or not scope.can_see(chunk.doc_id):
            continue
        passages.append(Passage(chunk=chunk, doc=scope.documents[chunk.doc_id], cosine=cosine.get(chunk_id),
                                bm25=bm25.get(chunk_id), rrf=score))
    return passages
