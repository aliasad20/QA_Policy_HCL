"""Version linking and lifecycle resolution (FR-04).

For every document family (all versions of one policy) decide which version is the
current approved one. Uploading a newer file does not make it current: approval status,
effective date and explicit supersession decide.

Resolution order
1. Resolve "Supersedes: ..." references to documents in the same family.
2. Drafts are `draft`; documents declared superseded are `superseded`.
3. Approved documents whose effective date is in the future are `not_yet_effective`.
4. An approved, effective document that another approved, effective document explicitly
   supersedes is `superseded`.
5. If exactly one approved, effective document remains, it is `current`.
6. If several remain with no supersession link between them, the one with a strictly
   later known effective date is `current` and the others are `superseded`, with a note
   that this was inferred. If dates cannot separate them, all are `conflict`: the system
   flags them instead of choosing.
7. Documents with no approval status stay `unknown`.
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date

from src.ingestion.metadata import version_key
from src.schemas.document import (LC_CONFLICT, LC_CURRENT, LC_DRAFT, LC_NOT_YET_EFFECTIVE, LC_SUPERSEDED, LC_UNKNOWN,
                                  STATUS_APPROVED, STATUS_DRAFT, STATUS_SUPERSEDED, UNKNOWN, DocumentMetadata)
from src.storage.registry import Registry

_VERSION_REF = re.compile(r"v(?:ersion)?\.?\s*(\d+(?:\.\d+){0,2})\b|\b(\d+\.\d+(?:\.\d+)?)\b", re.IGNORECASE)


def _resolve_reference(doc: DocumentMetadata, family: list[DocumentMetadata]) -> str:
    """Map 'Travel and Expense Policy v1.0' to the doc_id of that version in the same family."""
    if not doc.supersedes:
        return ""
    by_id = {d.doc_id: d for d in family}
    if doc.supersedes in by_id and doc.supersedes != doc.doc_id:
        return doc.supersedes
    match = _VERSION_REF.search(doc.supersedes)
    if not match:
        return ""
    wanted = version_key(match.group(1) or match.group(2))
    for other in family:
        if other.doc_id != doc.doc_id and wanted is not None and version_key(other.version) == wanted:
            return other.doc_id
    return ""


def resolve_family(family: list[DocumentMetadata], today: date | None = None) -> list[DocumentMetadata]:
    """Return the family with lifecycle fields filled in (pure function, easy to unit test)."""
    today_iso = (today or date.today()).isoformat()
    docs = [d.model_copy(deep=True) for d in family]
    by_id = {d.doc_id: d for d in docs}

    for doc in docs:
        doc.lifecycle, doc.lifecycle_note, doc.superseded_by = LC_UNKNOWN, "", ""
        doc.warnings = [w for w in doc.warnings if not w.startswith("[version]")]
        doc.supersedes_doc_id = _resolve_reference(doc, docs)
        if doc.supersedes and not doc.supersedes_doc_id:
            doc.warnings.append(f"[version] 'Supersedes: {doc.supersedes}' does not match any indexed document")

    effective: list[DocumentMetadata] = []
    for doc in docs:
        if doc.status == STATUS_DRAFT:
            doc.lifecycle, doc.lifecycle_note = LC_DRAFT, "Draft: not approved, not in force"
        elif doc.status == STATUS_SUPERSEDED:
            doc.lifecycle, doc.lifecycle_note = LC_SUPERSEDED, "Declared superseded"
        elif doc.status == STATUS_APPROVED:
            if doc.effective_date != UNKNOWN and doc.effective_date > today_iso:
                doc.lifecycle, doc.lifecycle_note = LC_NOT_YET_EFFECTIVE, f"Approved but not effective until {doc.effective_date}"
            else:
                effective.append(doc)
        else:
            doc.lifecycle, doc.lifecycle_note = LC_UNKNOWN, "Approval status unknown"

    # explicit supersession between approved, effective documents
    effective_ids = {d.doc_id for d in effective}
    for newer in effective:
        older = by_id.get(newer.supersedes_doc_id)
        if older is not None and older.doc_id in effective_ids:
            older.lifecycle, older.superseded_by = LC_SUPERSEDED, newer.doc_id
            older.lifecycle_note = f"Superseded by v{newer.version} (explicit reference)"
    candidates = [d for d in effective if d.lifecycle != LC_SUPERSEDED]

    if len(candidates) == 1:
        only = candidates[0]
        only.lifecycle = LC_CURRENT
        only.lifecycle_note = "Current approved version" + (
            "" if only.effective_date != UNKNOWN else " (effective date unknown)")
    elif len(candidates) > 1:
        dated = sorted((d for d in candidates if d.effective_date != UNKNOWN), key=lambda d: d.effective_date, reverse=True)
        undated = [d for d in candidates if d.effective_date == UNKNOWN]
        if dated and not undated and (len(dated) == 1 or dated[0].effective_date > dated[1].effective_date):
            winner = dated[0]
            winner.lifecycle = LC_CURRENT
            winner.lifecycle_note = "Current approved version (latest effective date; supersession inferred, no explicit link)"
            winner.warnings.append("[version] Supersession inferred from effective dates; no explicit 'Supersedes' link")
            for other in dated[1:]:
                other.lifecycle, other.superseded_by = LC_SUPERSEDED, winner.doc_id
                other.lifecycle_note = f"Superseded by v{winner.version} (inferred from effective date)"
        else:
            labels = ", ".join(sorted(f"v{d.version}" for d in candidates))
            for doc in candidates:
                doc.lifecycle = LC_CONFLICT
                doc.lifecycle_note = f"Unresolved: several approved versions ({labels}) with no supersession link or deciding effective date"
                doc.warnings.append(f"[version] {doc.lifecycle_note}")
    return docs


def relink_versions(registry: Registry, today: date | None = None) -> list[str]:
    """Recompute lifecycle for every family and persist it. Returns family-level notes."""
    families: dict[str, list[DocumentMetadata]] = defaultdict(list)
    for doc in registry.list_documents():
        families[doc.family_id].append(doc)
    notes: list[str] = []
    for family_id, family in sorted(families.items()):
        resolved = resolve_family(family, today)
        for doc in resolved:
            registry.update_document(doc)
        lifecycles = {d.lifecycle for d in resolved}
        if LC_CONFLICT in lifecycles:
            notes.append(f"{family_id}: unresolved version conflict")
        elif LC_CURRENT not in lifecycles:
            notes.append(f"{family_id}: no current approved version identified")
    return notes
