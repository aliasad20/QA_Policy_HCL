"""Access filter (FR-07): decide which documents a role may search, before any search runs."""
from __future__ import annotations

from dataclasses import dataclass

from src.core.access_control import allowed_visibilities
from src.schemas.document import DocumentMetadata
from src.storage.registry import Registry


@dataclass(frozen=True)
class AccessScope:
    role: str
    visibilities: frozenset[str]
    documents: dict[str, DocumentMetadata]   # doc_id -> metadata, authorised documents only

    @property
    def doc_ids(self) -> list[str]:
        return sorted(self.documents)

    def can_see(self, doc_id: str) -> bool:
        return doc_id in self.documents


def build_scope(registry: Registry, role: str) -> AccessScope:
    visibilities = allowed_visibilities(role)
    documents = {d.doc_id: d for d in registry.list_documents(visibilities)}
    return AccessScope(role=role, visibilities=visibilities, documents=documents)
