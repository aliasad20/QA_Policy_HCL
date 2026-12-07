"""Version linking (FR-04): decide which document in each policy family is current.

Deterministic rules, applied whenever a document is added:
  1. Drafts are never current                          -> "draft"
  2. Approved but effective in the future              -> "pending"
  3. Version not stated, so it cannot be ordered       -> "unknown" (flagged in answers)
  4. Highest stated version in force                   -> "current"
  5. Every other version in force                      -> "superseded", linked to the current one

The newest *upload* is not necessarily the current policy: a draft v3 uploaded after v2 leaves
v2 current.
"""
from __future__ import annotations

import re
from datetime import date

from src.storage.registry import UNKNOWN, DocumentRecord, Registry

_VERSION = re.compile(r"^v?(\d+(?:\.\d+)*)$", re.I)
_REQUEST = re.compile(r"\b(?:v|ver\.?|version)\s*(\d+(?:\.\d+)*)\b", re.I)


def version_key(version: str) -> tuple[int, ...] | None:
    """'2' and '2.0' compare equal; non-numeric versions cannot be ordered."""
    m = _VERSION.match(version.strip()) if version and version != UNKNOWN else None
    if not m:
        return None
    parts = [int(p) for p in m.group(1).split(".")]
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def compute_statuses(docs: list[DocumentRecord], today: date | None = None) -> dict[str, tuple[str, str | None]]:
    today_iso = (today or date.today()).isoformat()
    result: dict[str, tuple[str, str | None]] = {}
    in_force: list[DocumentRecord] = []
    for d in docs:
        if d.approval == "draft":
            result[d.doc_id] = ("draft", None)
        elif d.effective_date != UNKNOWN and d.effective_date > today_iso:
            result[d.doc_id] = ("pending", None)
        elif version_key(d.version) is None:
            result[d.doc_id] = ("unknown", None)
        else:
            in_force.append(d)
    if in_force:
        in_force.sort(key=lambda d: (version_key(d.version), d.effective_date if d.effective_date != UNKNOWN else ""))
        current = in_force[-1]
        result[current.doc_id] = ("current", None)
        for d in in_force[:-1]:
            result[d.doc_id] = ("superseded", current.doc_id)
    return result


def relink_family(registry: Registry, family: str, today: date | None = None,
                  new_doc_id: str | None = None) -> list[str]:
    """Recompute statuses for one family; returns human-readable descriptions of what changed for
    the *other* documents (the new document's own status is reported with the document)."""
    members = registry.family_members(family)
    statuses = compute_statuses(members, today)
    changes = []
    by_id = {d.doc_id: d for d in members}
    for doc_id, (status, superseded_by) in statuses.items():
        doc = by_id[doc_id]
        if doc_id != new_doc_id and (doc.status, doc.superseded_by) != (status, superseded_by):
            note = f"{doc.label}: {doc.status} -> {status}"
            if superseded_by:
                note += f" (superseded by {by_id[superseded_by].label})"
            changes.append(note)
    registry.set_statuses(statuses)
    return changes


def requested_versions(question: str) -> list[tuple[int, ...]]:
    """Versions a question explicitly asks about ('What did version 1 say ...?')."""
    keys = [version_key(m.group(1)) for m in _REQUEST.finditer(question)]
    return [k for k in keys if k is not None]
