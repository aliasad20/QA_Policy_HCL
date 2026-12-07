from __future__ import annotations

from pydantic import BaseModel, Field

# Response statuses
ANSWERED = "answered"
COMPARED = "compared"
NOT_FOUND = "not_found"
CONFLICT = "conflict"
CLARIFICATION_REQUIRED = "clarification_required"
ACCESS_DENIED = "access_denied"

ABSTAIN_STATUSES = {NOT_FOUND, CLARIFICATION_REQUIRED, ACCESS_DENIED}

DISCLAIMER = (
    "Document-grounded information only. This is not a binding legal or compliance decision; "
    "confirm with the policy owner where it matters."
)


class Citation(BaseModel):
    ref: str                       # "1", "2", ... as shown in the answer
    chunk_id: str
    doc_id: str
    title: str
    version: str
    effective_date: str
    status: str
    lifecycle: str
    section: str
    clause: str | None = None
    page: int | None = None
    locator: str                   # human-readable location
    quote: str                     # verbatim supporting text from the passage
    source_file: str
    content_hash: str              # hash of the passage, so reviewers can confirm it is unchanged


class Claim(BaseModel):
    text: str
    citations: list[str] = Field(default_factory=list)   # citation refs
    support_score: float = 0.0


class RetrievedPassage(BaseModel):
    chunk_id: str
    doc_id: str
    title: str
    version: str
    lifecycle: str
    section: str
    page: int | None = None
    relevance: float = 0.0
    cosine: float | None = None
    bm25: float | None = None
    used: bool = False
    dropped_reason: str | None = None
    text: str = ""
    content_hash: str = ""


class Difference(BaseModel):
    kind: str                      # changed | only_in_a | only_in_b | unchanged
    topic: str = ""
    summary: str = ""
    a_text: str | None = None
    b_text: str | None = None
    a_ref: str | None = None
    b_ref: str | None = None
    quantity_changes: list[str] = Field(default_factory=list)


class AnswerResponse(BaseModel):
    request_id: str
    status: str
    mode: str = "qa"               # qa | compare
    question: str
    answer: str
    claims: list[Claim] = Field(default_factory=list)
    citations: list[Citation] = Field(default_factory=list)
    differences: list[Difference] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    missing_evidence: str | None = None
    clarifying_question: str | None = None
    retrieved: list[RetrievedPassage] = Field(default_factory=list)
    composer: str = "none"
    embedder: str = ""
    index_version: str = ""
    latency_ms: int = 0
    disclaimer: str = DISCLAIMER
