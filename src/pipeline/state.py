"""State passed between the LangGraph nodes. Each node returns only the keys it changes."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, TypedDict

from src.core.auth import User
from src.retrieval.access_filter import AccessScope
from src.retrieval.hybrid import Passage
from src.retrieval.keyword_search import KeywordIndex
from src.retrieval.reranker import SupportSentence
from src.schemas.response import Citation, Claim, Difference


@dataclass
class DraftClaim:
    """A statement proposed by the composer, before verification."""

    text: str
    chunk_ids: list[str]
    quote: str = ""
    flagged: bool = False          # shown as a flagged alternative (conflicts / unknown-status sources)


@dataclass
class Conflict:
    """Two evidence sentences that give different values for the same thing."""

    primary: SupportSentence
    other: SupportSentence
    kind: str                      # approved_vs_approved | approved_vs_unknown | unknown_vs_unknown
    detail: str = ""


class PipelineState(TypedDict, total=False):
    request_id: str
    question: str
    user: User
    mode: str                              # qa | compare
    compare_request: dict[str, Any] | None
    started: float

    guard_flags: list[str]
    scope: AccessScope
    keyword_index: KeywordIndex
    question_terms: list[str]
    route: str                             # next step chosen by a node

    candidates: list[Passage]              # everything retrieved (authorised only)
    evidence: list[Passage]                # after the version / conflict check
    support: list[SupportSentence]
    conflicts: list[Conflict]
    drafts: list[DraftClaim]
    composer: str

    status: str
    answer: str
    claims: list[Claim]
    citations: list[Citation]
    differences: list[Difference]
    warnings: list[str]
    version_notes: dict[str, list[str]]  # family_id -> notes about versions that were not used
    missing_evidence: str | None
    clarifying_question: str | None
    extra_visibilities: list[str]       # visibility labels of compared documents, for the audit record
    response: Any                       # the final AnswerResponse
