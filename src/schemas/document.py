from __future__ import annotations

from pydantic import BaseModel, Field

UNKNOWN = "unknown"

# Declared status (what the document or the admin says about itself)
STATUS_APPROVED = "approved"
STATUS_DRAFT = "draft"
STATUS_SUPERSEDED = "superseded"

# Resolved lifecycle (what the version resolver concludes for the whole family)
LC_CURRENT = "current"
LC_SUPERSEDED = "superseded"
LC_DRAFT = "draft"
LC_NOT_YET_EFFECTIVE = "not_yet_effective"
LC_CONFLICT = "conflict"
LC_UNKNOWN = "unknown"


class DocumentMetadata(BaseModel):
    """One row of the document registry. Anything not found is the string 'unknown', never a guess."""

    doc_id: str
    family_id: str
    title: str
    version: str = UNKNOWN
    effective_date: str = UNKNOWN          # ISO date (YYYY-MM-DD) or 'unknown'
    status: str = UNKNOWN                  # approved | draft | superseded | unknown
    lifecycle: str = LC_UNKNOWN            # current | superseded | draft | not_yet_effective | conflict | unknown
    lifecycle_note: str = ""
    visibility: str
    supersedes: str = ""                   # reference text as written in the document / given by the admin
    supersedes_doc_id: str = ""
    superseded_by: str = ""
    owner: str = UNKNOWN
    reference_code: str = ""               # the document's own identifier, e.g. NCT-FIN-POL-002
    doc_type: str = "policy"               # policy | sop | guidance
    source: str = "uploaded"               # synthetic | public | uploaded
    issuer: str = UNKNOWN
    license: str = ""
    source_url: str = ""
    source_file: str
    file_type: str
    content_hash: str
    n_chunks: int = 0
    provenance: dict[str, str] = Field(default_factory=dict)  # field -> document | admin | filename | derived
    warnings: list[str] = Field(default_factory=list)
    ingested_at: str = ""
    ingested_by: str = ""

    @property
    def label(self) -> str:
        return f"{self.title} v{self.version}" if self.version != UNKNOWN else f"{self.title} (version unknown)"


class Chunk(BaseModel):
    chunk_id: str
    doc_id: str
    ord: int
    section_number: str = ""
    section_title: str = ""
    clause_range: str = ""
    page_start: int | None = None
    page_end: int | None = None
    text: str
    n_words: int = 0
    content_hash: str = ""

    @property
    def section_label(self) -> str:
        return " ".join(p for p in (self.section_number, self.section_title) if p).strip() or "Unlabelled passage"


class DocumentOut(BaseModel):
    doc_id: str
    family_id: str
    title: str
    version: str
    effective_date: str
    status: str
    lifecycle: str
    lifecycle_note: str
    visibility: str
    owner: str
    doc_type: str
    source: str
    issuer: str
    license: str
    source_url: str
    source_file: str
    n_chunks: int
    warnings: list[str]


class IngestResult(BaseModel):
    doc_id: str
    title: str
    version: str
    status: str
    lifecycle: str
    visibility: str
    n_chunks: int
    skipped: bool = False
    warnings: list[str] = Field(default_factory=list)
