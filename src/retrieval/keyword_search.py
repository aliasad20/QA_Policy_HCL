"""BM25 keyword search (FR-02). Finds exact terms that embeddings blur: "section 4.2",
"FIN-POL-004", "USD 0.40".

The index is built per set of visibility levels from SQL that already applies the access filter,
so restricted text never enters a caller's keyword index. Indexes are cached and rebuilt only when
the registry revision changes.
"""
from __future__ import annotations

import threading
from collections import Counter, OrderedDict
from collections.abc import Iterable
from dataclasses import dataclass

import numpy as np
from rank_bm25 import BM25Okapi

from src.core.text import content_tokens
from src.ingestion.chunker import contextualize
from src.storage.registry import Registry


@dataclass
class _Index:
    bm25: BM25Okapi | None
    ids: list[str]
    doc_freq: Counter
    size: int


class KeywordIndex:
    def __init__(self, registry: Registry, cache_size: int = 16):
        self.registry = registry
        self._cache: OrderedDict[tuple, _Index] = OrderedDict()
        self._cache_size = cache_size
        self._lock = threading.Lock()

    def _index(self, levels: Iterable[str], doc_ids: Iterable[str] | None) -> _Index:
        levels = tuple(sorted(set(levels)))
        doc_key = tuple(sorted(set(doc_ids))) if doc_ids is not None else None
        key = (self.registry.revision(), levels, doc_key)
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
                return self._cache[key]
        chunks = self.registry.chunks_visible_to(levels, doc_key)
        docs = self.registry.get_documents(c.doc_id for c in chunks)
        corpus = [content_tokens(contextualize(docs[c.doc_id].title, c.section_title, c.text)) for c in chunks]
        doc_freq: Counter = Counter()
        for tokens in corpus:
            doc_freq.update(set(tokens))
        index = _Index(BM25Okapi(corpus) if corpus else None, [c.chunk_id for c in chunks], doc_freq, len(corpus))
        with self._lock:
            self._cache[key] = index
            while len(self._cache) > self._cache_size:
                self._cache.popitem(last=False)
        return index

    def search(self, query: str, levels: Iterable[str], k: int,
               doc_ids: Iterable[str] | None = None) -> list[tuple[str, float]]:
        index = self._index(levels, doc_ids)
        terms = content_tokens(query)
        if index.bm25 is None or not terms:
            return []
        scores = index.bm25.get_scores(terms)
        order = np.argsort(-scores)[:k]
        return [(index.ids[i], float(scores[i])) for i in order if scores[i] > 0]

    def term_stats(self, levels: Iterable[str]) -> tuple[Counter, int]:
        """Document frequency of every term among the chunks a caller may see (for IDF weights)."""
        index = self._index(levels, None)
        return index.doc_freq, index.size
