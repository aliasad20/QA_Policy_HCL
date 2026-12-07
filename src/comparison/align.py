"""Split two documents into clauses and pair the clauses that talk about the same thing."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from src.core.text import content_terms, extract_quantities, jaccard, split_sentences, strip_clause_prefix, weighted_coverage
from src.ingestion.chunker import PREAMBLE_TITLE
from src.schemas.document import Chunk, DocumentMetadata

MATCH_THRESHOLD = 0.40
TOPIC_THRESHOLD = 0.5
MIN_WORDS = 4


@dataclass
class ClauseItem:
    doc: DocumentMetadata | None      # None for a pasted excerpt
    chunk: Chunk | None
    raw: str                          # as written (citation quote)
    text: str                         # without clause number
    label: str | None                 # clause number, e.g. "4.1"
    section: str

    @property
    def terms(self) -> list[str]:
        return [t for t in content_terms(self.text) if not t[0].isdigit()]

    @property
    def subject_terms(self) -> list[str]:
        """Terms without the words that only express a quantity ('15 days' -> nothing)."""
        quantity_words = {t for q in extract_quantities(self.text) for t in content_terms(q.raw)}
        return [t for t in self.terms if t not in quantity_words]


def clauses_from_chunks(doc: DocumentMetadata, chunks: list[Chunk]) -> list[ClauseItem]:
    items: list[ClauseItem] = []
    seen: set[str] = set()
    for chunk in chunks:
        if chunk.section_title == PREAMBLE_TITLE:
            continue          # the header block (title, version, dates) is metadata, not a clause
        for raw in split_sentences(chunk.text):
            label, text = strip_clause_prefix(raw)
            if len(text.split()) < MIN_WORDS or raw in seen:     # overlap between chunks repeats a clause
                continue
            seen.add(raw)
            items.append(ClauseItem(doc=doc, chunk=chunk, raw=raw, text=text, label=label, section=chunk.section_label))
    return items


def clauses_from_text(text: str) -> list[ClauseItem]:
    items = []
    for raw in split_sentences(text):
        label, clean = strip_clause_prefix(raw)
        if len(clean.split()) >= 2:
            items.append(ClauseItem(doc=None, chunk=None, raw=raw, text=clean, label=label, section=""))
    return items


def select_by_topic(clauses: list[ClauseItem], topic: str, idf: Callable[[str], float]) -> list[ClauseItem]:
    """Keep the clauses that cover the topic (clause text first, section heading as context)."""
    topic_terms = content_terms(topic)
    if not topic_terms:
        return clauses
    selected = []
    for clause in clauses:
        coverage, _ = weighted_coverage(topic_terms, idf, set(content_terms(clause.text)), set(content_terms(clause.section)))
        if coverage >= TOPIC_THRESHOLD:
            selected.append(clause)
    return selected


def similarity(a: ClauseItem, b: ClauseItem) -> float:
    score = jaccard(a.subject_terms, b.subject_terms)
    if a.section and b.section and jaccard(content_terms(a.section), content_terms(b.section)) >= 0.6:
        score += 0.15
        if a.label and a.label == b.label:
            score += 0.10
    return score


def align(a_clauses: list[ClauseItem], b_clauses: list[ClauseItem]) -> list[tuple[ClauseItem | None, ClauseItem | None]]:
    """Greedy one-to-one pairing by similarity; unpaired clauses are returned with None on the other side."""
    scored = sorted(((similarity(a, b), i, j) for i, a in enumerate(a_clauses) for j, b in enumerate(b_clauses)), reverse=True)
    used_a: set[int] = set()
    used_b: set[int] = set()
    pairs: list[tuple[int | None, int | None]] = []
    for score, i, j in scored:
        if score < MATCH_THRESHOLD:
            break
        if i in used_a or j in used_b:
            continue
        used_a.add(i)
        used_b.add(j)
        pairs.append((i, j))
    pairs.sort(key=lambda p: p[0])
    result: list[tuple[ClauseItem | None, ClauseItem | None]] = [(a_clauses[i], b_clauses[j]) for i, j in pairs]
    result += [(a, None) for i, a in enumerate(a_clauses) if i not in used_a]
    result += [(None, b) for j, b in enumerate(b_clauses) if j not in used_b]
    return result
