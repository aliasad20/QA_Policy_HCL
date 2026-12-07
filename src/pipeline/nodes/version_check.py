"""Version and conflict check (FR-04).

* Keeps passages from current approved versions and from documents whose status is
  unknown (those are flagged later, never silently trusted).
* Drops superseded, draft and not-yet-effective versions unless the user explicitly
  asked for that version.
* Detects contradictory statements: if two documents give different values for what
  the question asks, the system reports both instead of merging them.
"""
from __future__ import annotations

import re

from src.core.config import Settings
from src.core.text import jaccard, content_terms
from src.ingestion.metadata import version_key
from src.pipeline.state import Conflict, PipelineState
from src.retrieval.hybrid import Passage
from src.retrieval.reranker import SupportSentence, score_sentences
from src.schemas.document import (LC_CONFLICT, LC_CURRENT, LC_DRAFT, LC_NOT_YET_EFFECTIVE, LC_SUPERSEDED, LC_UNKNOWN)
from src.schemas.response import NOT_FOUND

_VERSION_MENTION = re.compile(r"\bv(?:ersion)?\.?\s*(\d+(?:\.\d+){0,2})\b", re.IGNORECASE)
_WANTS_PREVIOUS = re.compile(r"\b(previous|old|older|earlier|former|superseded|prior)\s+(version|policy|edition)\b", re.IGNORECASE)
_WANTS_DRAFT = re.compile(r"\bdraft\b", re.IGNORECASE)
_DAY_FAMILY = {"day": "day", "business_day": "day"}


def requested_versions(question: str) -> list[tuple[int, ...]]:
    keys = [version_key(m.group(1)) for m in _VERSION_MENTION.finditer(question)]
    return [k for k in keys if k is not None]


def _matches(version: str, wanted: list[tuple[int, ...]]) -> bool:
    key = version_key(version)
    if key is None:
        return False
    # "v2" matches 2.0 and 2.1; "v2.1" matches only 2.1
    return any(key[: len(w)] == w for w in wanted)


def authority(passage: Passage) -> int:
    """Higher is more authoritative when choosing which evidence to answer from."""
    if passage.requested:
        return 2
    return {LC_CURRENT: 2, LC_CONFLICT: 2, LC_UNKNOWN: 1}.get(passage.doc.lifecycle, 0)


def filter_versions(question: str, candidates: list[Passage]) -> tuple[list[Passage], dict[str, list[str]], bool]:
    """Return (kept passages, notes per family about unused versions, version_not_available)."""
    wanted = requested_versions(question)
    wants_previous = bool(_WANTS_PREVIOUS.search(question))
    wants_draft = bool(_WANTS_DRAFT.search(question))

    def selected(passage: Passage) -> bool:
        """Did the user explicitly ask for this particular version?"""
        doc = passage.doc
        return ((bool(wanted) and _matches(doc.version, wanted))
                or (wants_previous and doc.lifecycle == LC_SUPERSEDED)
                or (wants_draft and doc.lifecycle == LC_DRAFT))

    # families in which a specific version was asked for: only that version is used there
    selective_families = {p.doc.family_id for p in candidates if selected(p)}

    kept: list[Passage] = []
    notes: dict[str, list[str]] = {}
    noted: set[str] = set()
    for passage in candidates:
        doc = passage.doc
        lifecycle = doc.lifecycle
        if doc.family_id in selective_families:
            if selected(passage):
                passage.requested = True
                kept.append(passage)
            else:
                passage.dropped_reason = "a different version was explicitly requested"
            continue
        if lifecycle in (LC_CURRENT, LC_CONFLICT, LC_UNKNOWN):
            kept.append(passage)
            continue
        reason = {
            LC_SUPERSEDED: doc.lifecycle_note or "superseded",
            LC_DRAFT: "draft, not approved and not in force",
            LC_NOT_YET_EFFECTIVE: doc.lifecycle_note or "approved but not yet effective",
        }.get(lifecycle, f"lifecycle '{lifecycle}'")
        passage.dropped_reason = reason
        if doc.doc_id not in noted and passage.coverage >= 0.5:
            noted.add(doc.doc_id)
            notes.setdefault(doc.family_id, []).append(f"Not used: {doc.label} ({reason[0].lower() + reason[1:]}).")
    not_available = bool(wanted) and not any(_matches(p.doc.version, wanted) for p in candidates)
    return kept, notes, not_available


def _comparable_difference(a: SupportSentence, b: SupportSentence) -> str | None:
    """Describe a differing quantity of the same kind in two sentences, if there is one."""
    def by_unit(sentence: SupportSentence) -> dict[str, set[float]]:
        units: dict[str, set[float]] = {}
        for quantity in sentence.quantities:
            units.setdefault(_DAY_FAMILY.get(quantity.unit, quantity.unit), set()).add(quantity.value)
        return units

    ua, ub = by_unit(a), by_unit(b)
    for unit in ua.keys() & ub.keys():
        if ua[unit].isdisjoint(ub[unit]):
            raw_a = next(q.raw for q in a.quantities if _DAY_FAMILY.get(q.unit, q.unit) == unit)
            raw_b = next(q.raw for q in b.quantities if _DAY_FAMILY.get(q.unit, q.unit) == unit)
            return f"{raw_a} vs {raw_b}"
    return None


def detect_conflicts(support: list[SupportSentence], threshold: float) -> list[Conflict]:
    """Find evidence sentences from different documents that answer the question with different values."""
    focus = [s for s in support if s.score >= threshold]
    if len(focus) < 2:
        return []
    focus.sort(key=lambda s: (authority(s.passage), s.rank), reverse=True)
    anchor = focus[0]
    anchor_terms = [t for t in content_terms(anchor.text) if not t[0].isdigit()]
    conflicts: list[Conflict] = []
    seen_docs = {anchor.passage.doc.doc_id}
    for other in focus[1:]:
        doc = other.passage.doc
        if doc.doc_id in seen_docs:
            continue
        other_terms = [t for t in content_terms(other.text) if not t[0].isdigit()]
        if jaccard(anchor_terms, other_terms) < 0.25:
            continue
        detail = _comparable_difference(anchor, other)
        if detail is None:
            continue
        seen_docs.add(doc.doc_id)
        a_unknown = anchor.passage.doc.lifecycle == LC_UNKNOWN
        b_unknown = doc.lifecycle == LC_UNKNOWN
        kind = "unknown_vs_unknown" if a_unknown and b_unknown else (
            "approved_vs_unknown" if a_unknown or b_unknown else "approved_vs_approved")
        conflicts.append(Conflict(primary=anchor, other=other, kind=kind, detail=detail))
    return conflicts


def make_version_check(settings: Settings):
    def version_check(state: PipelineState) -> dict:
        question = state["question"]
        kept, notes, not_available = filter_versions(question, state.get("candidates", []))
        update: dict = {"version_notes": notes}
        if not_available:
            versions = ", ".join("v" + ".".join(map(str, v)) for v in requested_versions(question))
            update.update(
                evidence=[], support=[], conflicts=[], status=NOT_FOUND, route="finalize",
                answer="I could not find that version among the documents you are authorised to view.",
                missing_evidence=f"No document with version {versions} is available to you for this topic. "
                                 "It may not exist, or it may not be visible to your role.",
            )
            return update
        kept = kept[: max(settings.top_k_final * 2, settings.top_k_final)]
        support = score_sentences(question, state["question_terms"], kept, state["keyword_index"])
        conflicts = detect_conflicts(support, settings.min_sentence_support)
        update.update(evidence=kept, support=support, conflicts=conflicts, route="evidence_check")
        return update

    return version_check
