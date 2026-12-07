"""Hybrid retrieval (FR-02): vector search + BM25, merged with reciprocal rank fusion, then reranked.

    question ──► vector top-N ─┐
             └─► BM25 top-N ───┴─► RRF merge ─► pool ─► reranker ─► threshold ─► top-k passages

Config A (baseline) uses the vector ranking alone and the cosine score as relevance.
Every returned passage carries its document record, so later steps can see version status
without another lookup.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

import numpy as np

from src.core.config import Settings
from src.ingestion.chunker import contextualize
from src.ingestion.embedder import Embedder
from src.retrieval.access_filter import enforce_visibility
from src.retrieval.keyword_search import KeywordIndex
from src.retrieval.reranker import CrossEncoderReranker
from src.retrieval.vector_search import vector_search
from src.storage.registry import ChunkRecord, DocumentRecord, Registry
from src.storage.vector_store import VectorStore


@dataclass
class Passage:
    chunk: ChunkRecord
    doc: DocumentRecord
    relevance: float = 0.0
    vector_score: float | None = None
    bm25_score: float | None = None
    rerank_score: float | None = None
    rank: int = 0

    @property
    def chunk_id(self) -> str:
        return self.chunk.chunk_id

    @property
    def visibility(self) -> str:
        return self.chunk.visibility

    @property
    def text(self) -> str:
        return self.chunk.text

    @property
    def context(self) -> str:
        return contextualize(self.doc.title, self.chunk.section_title, self.chunk.text)

    def location(self) -> str:
        """Human citation: 'Travel Policy v2.0, section 4 (Expense Claims), p. 4'."""
        parts = [self.doc.label]
        sec = self.chunk.section
        if sec:
            prefix = "appendix" if sec.isalpha() else "section"
            parts.append(f"{prefix} {sec} ({self.chunk.section_title})" if self.chunk.section_title
                         else f"{prefix} {sec}")
        elif self.chunk.section_title:
            parts.append(f'"{self.chunk.section_title}"')
        if self.chunk.page_start:
            pages = (f"p. {self.chunk.page_start}" if self.chunk.page_end in (None, self.chunk.page_start)
                     else f"pp. {self.chunk.page_start}-{self.chunk.page_end}")
            parts.append(pages)
        return ", ".join(parts)


@dataclass
class RetrievalResult:
    passages: list[Passage]                          # above the relevance threshold, best first
    dropped: list[Passage] = field(default_factory=list)   # closest passages below it
    scorer: str = "vector"                           # what `relevance` means: "rerank" or "vector"


def rrf(rankings: list[list[str]], k: int = 60) -> list[str]:
    """Reciprocal rank fusion: score = sum of 1 / (k + rank) over the lists an item appears in."""
    scores: dict[str, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking, start=1):
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + rank)
    return sorted(scores, key=scores.get, reverse=True)


class HybridRetriever:
    def __init__(self, settings: Settings, registry: Registry, vector_store: VectorStore, embedder: Embedder,
                 keyword_index: KeywordIndex, reranker: CrossEncoderReranker | None):
        self.settings = settings
        self.registry = registry
        self.vector_store = vector_store
        self.embedder = embedder
        self.keyword_index = keyword_index
        self.reranker = reranker

    @property
    def scorer(self) -> str:
        return "rerank" if self.reranker else "vector"

    @property
    def min_score(self) -> float:
        s = self.settings
        return s.min_rerank_score if self.reranker else s.min_vector_score

    @property
    def strong_score(self) -> float:
        s = self.settings
        return s.strong_rerank_score if self.reranker else s.strong_vector_score

    def retrieve(self, query: str, levels: Iterable[str], top_k: int | None = None,
                 doc_ids: Iterable[str] | None = None, apply_threshold: bool = True) -> RetrievalResult:
        s = self.settings
        levels = list(levels)
        doc_ids = list(doc_ids) if doc_ids is not None else None
        top_k = top_k or s.top_k
        if not levels or not query.strip():
            return RetrievalResult([], [], self.scorer)

        vec_hits = vector_search(self.vector_store, self.embedder, query, levels, s.candidates_per_retriever, doc_ids)
        vec_scores = {h.chunk_id: h.score for h in vec_hits}
        rankings = [[h.chunk_id for h in vec_hits]]
        bm25_scores: dict[str, float] = {}
        if s.hybrid:
            bm25_hits = self.keyword_index.search(query, levels, s.candidates_per_retriever, doc_ids)
            bm25_scores = dict(bm25_hits)
            rankings.append([cid for cid, _ in bm25_hits])
        ordered = rrf(rankings, s.rrf_k) if s.hybrid else rankings[0]
        pool_ids = ordered[: s.rerank_pool]

        chunks = self.registry.get_chunks(pool_ids)
        docs = self.registry.get_documents(c.doc_id for c in chunks.values())
        pool = [Passage(chunks[cid], docs[chunks[cid].doc_id], vector_score=vec_scores.get(cid),
                        bm25_score=bm25_scores.get(cid)) for cid in pool_ids if cid in chunks]
        pool = enforce_visibility(pool, levels)
        if not pool:
            return RetrievalResult([], [], self.scorer)

        if self.reranker:
            for p, score in zip(pool, self.reranker.score(query, [p.context for p in pool])):
                p.rerank_score = p.relevance = score
        else:
            missing = [p for p in pool if p.vector_score is None]
            if missing:   # BM25-only hits: score them on the same cosine scale
                q = self.embedder.embed([query])[0]
                for p, vec in zip(missing, self.embedder.embed([p.context for p in missing])):
                    p.vector_score = float(np.dot(q, vec))
            for p in pool:
                p.relevance = p.vector_score

        pool.sort(key=lambda p: p.relevance, reverse=True)
        for i, p in enumerate(pool, start=1):
            p.rank = i
        if not apply_threshold:
            return RetrievalResult(pool[:top_k], [], self.scorer)
        kept = [p for p in pool if p.relevance >= self.min_score]
        dropped = [p for p in pool if p.relevance < self.min_score]
        return RetrievalResult(kept[:top_k], dropped[:3], self.scorer)
