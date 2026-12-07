"""BM25 keyword search.

Exact terms matter in policy text ("per diem", "Section 4.2", "NCT-FIN-POL-002"), and
embeddings alone can miss them. The BM25 index is built only from the chunks the caller
is authorised to see and is cached per (index version, visibility set), so restricted
text never enters the search structure, or its term statistics, for another role.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass

import numpy as np
from rank_bm25 import BM25Okapi

from src.core.text import GENERIC_TERMS, GENERIC_WEIGHT, bm25_idf, content_terms
from src.ingestion.chunker import embedding_text
from src.retrieval.access_filter import AccessScope
from src.schemas.document import Chunk
from src.storage.registry import Registry


@dataclass
class KeywordIndex:
    chunks: list[Chunk]
    term_sets: list[set[str]]
    doc_freq: dict[str, int]
    bm25: BM25Okapi | None

    def idf(self, term: str) -> float:
        """Smoothed IDF over the authorised chunks; terms that never occur get the highest weight."""
        return bm25_idf(len(self.chunks), self.doc_freq.get(term, 0))

    def weight(self, term: str) -> float:
        """Weight of a question term in coverage checks: IDF, discounted for answer-type words."""
        return self.idf(term) * (GENERIC_WEIGHT if term in GENERIC_TERMS else 1.0)

    def search(self, question: str, k: int) -> list[tuple[str, float]]:
        terms = content_terms(question)
        if self.bm25 is None or not terms:
            return []
        scores = self.bm25.get_scores(terms)
        order = np.argsort(scores)[::-1][:k]
        return [(self.chunks[i].chunk_id, float(scores[i])) for i in order if scores[i] > 0]


_CACHE: dict[tuple[str, str, frozenset[str]], KeywordIndex] = {}
_LOCK = threading.Lock()


def get_keyword_index(registry: Registry, scope: AccessScope) -> KeywordIndex:
    key = (str(registry.path), registry.index_version, scope.visibilities)
    with _LOCK:
        cached = _CACHE.get(key)
        if cached is not None:
            return cached
    chunks = registry.chunks_for_documents(scope.doc_ids)
    tokenised = [content_terms(embedding_text(scope.documents[c.doc_id].title, scope.documents[c.doc_id].version, c))
                 for c in chunks]
    doc_freq: dict[str, int] = {}
    for terms in tokenised:
        for term in set(terms):
            doc_freq[term] = doc_freq.get(term, 0) + 1
    index = KeywordIndex(chunks=chunks, term_sets=[set(t) for t in tokenised], doc_freq=doc_freq,
                         bm25=BM25Okapi(tokenised) if tokenised else None)
    with _LOCK:
        stale = [k for k in _CACHE if k[0] == key[0] and k[1] != key[1]]
        for k in stale:
            _CACHE.pop(k, None)
        _CACHE[key] = index
    return index


def keyword_search(question: str, index: KeywordIndex, k: int) -> list[tuple[str, float]]:
    return index.search(question, k)
