"""Rerank fused candidates and score how well each one covers the question.

The rerank score blends three signals: IDF-weighted coverage of the question's terms
(precise wording), cosine similarity (meaning) and the fused rank. Coverage is also kept
on its own because the evidence check uses it to decide between answering and abstaining.
A cross-encoder could replace this later; a deterministic scorer keeps the prototype
reproducible and runnable offline.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from src.core.text import (GENERIC_TERMS, Quantity, content_terms, extract_quantities, split_sentences, strip_clause_prefix,
                           weighted_coverage)
from src.retrieval.hybrid import Passage
from src.retrieval.keyword_search import KeywordIndex

W_COVERAGE, W_COSINE, W_RRF = 0.55, 0.25, 0.20


def passage_context_terms(passage: Passage) -> set[str]:
    """Terms from the document title and section heading: context a clause relies on but does not repeat."""
    return set(content_terms(f"{passage.doc.title} {passage.chunk.section_title}"))


def rerank(question_terms: list[str], passages: list[Passage], index: KeywordIndex) -> list[Passage]:
    if not passages:
        return []
    max_cosine = max((p.cosine or 0.0) for p in passages) or 1.0
    max_rrf = max(p.rrf for p in passages) or 1.0
    for passage in passages:
        primary = set(content_terms(passage.chunk.text))
        passage.coverage, passage.missing_terms = weighted_coverage(
            question_terms, index.weight, primary, passage_context_terms(passage))
        cosine = max(passage.cosine or 0.0, 0.0) / max_cosine
        passage.relevance = round(W_COVERAGE * passage.coverage + W_COSINE * cosine + W_RRF * passage.rrf / max_rrf, 4)
    return sorted(passages, key=lambda p: p.relevance, reverse=True)


# --------------------------------------------------------------------------- sentence-level support

_ASKS_QUANTITY = re.compile(
    r"\b(when|how many|how much|how long|how often|how soon|how quickly|how far|deadlines?|limits?|maximum|minimum|cap|rates?|"
    r"allowances?|per diem|within|by when|time ?frames?|periods?|thresholds?|entitle[a-z]*|notice)\b", re.IGNORECASE)
_HAS_NUMBER = re.compile(r"\d|\b(one|two|three|four|five|six|seven|eight|nine|ten|twelve|quarterly|annually|monthly|immediately)\b",
                         re.IGNORECASE)
MIN_SENTENCE_WORDS = 4


@dataclass
class SupportSentence:
    """One clause of an evidence passage, scored against the question."""

    passage: Passage
    raw: str                      # exactly as it appears in the passage (used as the citation quote)
    text: str                     # without the clause number / list marker
    clause: str | None
    score: float                  # coverage in [0, 1]; compared with the evidence threshold
    rank: float = 0.0             # score plus tie-breakers; used only for ordering
    missing: list[str] = field(default_factory=list)      # question terms found neither in the clause nor its heading
    quantities: list[Quantity] = field(default_factory=list)

    @property
    def specific_missing(self) -> list[str]:
        """Missing terms that name a topic (answer-type words such as 'limit' do not count)."""
        return [t for t in self.missing if t not in GENERIC_TERMS]

    def is_answer_evidence(self, threshold: float, strict: bool) -> bool:
        return self.score >= threshold and not (strict and self.specific_missing)


def asks_for_quantity(question: str) -> bool:
    return bool(_ASKS_QUANTITY.search(question))


def score_sentences(question: str, question_terms: list[str], passages: list[Passage], index: KeywordIndex) -> list[SupportSentence]:
    """Score every clause of the evidence passages by how completely it covers the question."""
    wants_quantity = asks_for_quantity(question)
    query = set(question_terms)
    scored: list[SupportSentence] = []
    for passage in passages:
        context = passage_context_terms(passage)
        heading = set(content_terms(passage.chunk.section_title))
        heading_overlap = len(heading & query) / len(heading) if heading else 0.0
        for raw in split_sentences(passage.chunk.text):
            clause, text = strip_clause_prefix(raw)
            if len(text.split()) < MIN_SENTENCE_WORDS:
                continue
            coverage, missing = weighted_coverage(question_terms, index.weight, set(content_terms(text)), context)
            if wants_quantity:
                coverage += 0.08 if _HAS_NUMBER.search(text) else -0.15
            scored.append(SupportSentence(
                passage=passage, raw=raw, text=text, clause=clause,
                score=round(min(max(coverage, 0.0), 1.0), 4),
                # a clause under a heading that matches the question outranks an equally good clause elsewhere
                rank=round(coverage + 0.05 * heading_overlap, 4),
                missing=missing, quantities=extract_quantities(text)))
    return sorted(scored, key=lambda s: s.rank, reverse=True)
