"""Work out which two documents (or versions) the user wants compared, and on what topic.

Only documents inside the caller's access scope are considered, so a comparison can
never be used to probe for restricted documents: an unauthorised target and a
non-existent target produce the same response.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from src.core.text import content_terms, stem, tokenize
from src.ingestion.metadata import version_key
from src.retrieval.access_filter import AccessScope
from src.schemas.document import LC_CONFLICT, LC_CURRENT, LC_DRAFT, LC_UNKNOWN, DocumentMetadata

_INTENT = re.compile(
    r"\b(compare|comparison|compared|difference|differences|differ|differs|what changed|changes? between|changed between|"
    r"changed from|versus|vs\.?)\b", re.IGNORECASE)
_VERSION_MENTION = re.compile(r"\bv(?:ersion)?\.?\s*(\d+(?:\.\d+){0,2})\b", re.IGNORECASE)
_COMPARE_WORDS = set(content_terms(
    "compare comparison compared difference differences differ differs changed change changes between versus vs "
    "version versions previous current old new latest earlier and with against document documents regarding about "
    "on say says rule rules"))
_SOP_WORDS = set(content_terms("standard operating procedure"))


@dataclass
class CompareTargets:
    doc_a: DocumentMetadata
    doc_b: DocumentMetadata
    topic: str = ""
    same_family: bool = False


class TargetsUnavailable(Exception):
    """The question names documents / versions that do not exist or are not visible to the caller."""


def has_compare_intent(question: str) -> bool:
    return bool(_INTENT.search(question))


def _title_terms(doc: DocumentMetadata) -> set[str]:
    terms = set(content_terms(doc.title))
    if doc.doc_type == "sop" or terms & _SOP_WORDS == _SOP_WORDS:
        terms = (terms - _SOP_WORDS) | {stem("sop")}
    return terms


def _preferred(family: list[DocumentMetadata]) -> DocumentMetadata | None:
    """The document that represents a family in a cross-document comparison."""
    for lifecycle in (LC_CURRENT, LC_UNKNOWN):
        matches = [d for d in family if d.lifecycle == lifecycle]
        if len(matches) == 1:
            return matches[0]
    return None


def resolve_from_question(question: str, scope: AccessScope) -> CompareTargets | None:
    question_terms = set(content_terms(question))
    families: dict[str, list[DocumentMetadata]] = {}
    for doc in scope.documents.values():
        families.setdefault(doc.family_id, []).append(doc)

    def score(family: list[DocumentMetadata], available: set[str]) -> tuple[float, set[str]]:
        terms = _title_terms(family[0])
        matched = terms & available
        return (len(matched) / len(terms) if terms else 0.0), matched

    ranked = sorted(((score(f, question_terms), fid) for fid, f in families.items()),
                    key=lambda item: (item[0][0], len(item[0][1])), reverse=True)
    if not ranked or ranked[0][0][0] < 0.5:
        return None
    (_, first_matched), first_id = ranked[0]
    first = families[first_id]
    used_terms = set(first_matched)

    versions = [version_key(m.group(1)) for m in _VERSION_MENTION.finditer(question)]
    versions = [v for v in versions if v is not None]

    def with_version(family: list[DocumentMetadata], wanted: tuple[int, ...]) -> DocumentMetadata | None:
        hits = [d for d in family if (version_key(d.version) or ())[: len(wanted)] == wanted]
        return hits[0] if len(hits) == 1 else None

    targets: tuple[DocumentMetadata, DocumentMetadata] | None = None
    same_family = False
    if len(versions) >= 2:
        a, b = with_version(first, versions[0]), with_version(first, versions[1])
        if a and b and a.doc_id != b.doc_id:
            targets, same_family = (a, b), True
        else:
            # Two versions were named but at least one is not available to this user.
            # Do not fall back to some other pair: that would answer a different question.
            raise TargetsUnavailable()
    if targets is None:
        # a second document family named in the question?
        remaining = question_terms - used_terms
        second_ranked = sorted(((score(f, remaining), fid) for fid, f in families.items() if fid != first_id),
                               key=lambda item: (item[0][0], len(item[0][1])), reverse=True)
        if second_ranked and second_ranked[0][0][0] >= 0.5:
            (_, second_matched), second_id = second_ranked[0]
            a, b = _preferred(first), _preferred(families[second_id])
            if a and b:
                # A is the document the question names first
                order = [stem(t) for t in tokenize(question)]

                def first_mention(terms: set[str]) -> int:
                    return min((order.index(t) for t in terms if t in order), default=len(order))

                targets = (a, b) if first_mention(first_matched - second_matched) <= first_mention(second_matched) else (b, a)
                used_terms |= second_matched
    if targets is None:
        # one family, "what changed": current version against the one it superseded
        current = next((d for d in first if d.lifecycle == LC_CURRENT), None)
        if current is not None:
            previous = next((d for d in first if d.doc_id == current.supersedes_doc_id or d.superseded_by == current.doc_id), None)
            if previous is not None:
                targets, same_family = (previous, current), True
        if targets is None and len(versions) == 1:
            other = with_version(first, versions[0])
            if other is not None and current is not None and other.doc_id != current.doc_id:
                targets, same_family = (other, current), True
    if targets is None:
        return None

    if same_family:
        a, b = targets
        ka, kb = version_key(a.version), version_key(b.version)
        if ka is not None and kb is not None and ka > kb:
            targets = (b, a)

    version_tokens = {t for m in _VERSION_MENTION.finditer(question) for t in tokenize(m.group(0))}
    topic_words = []
    for token in tokenize(question):
        term = stem(token)
        if term in used_terms or term in _COMPARE_WORDS or token in version_tokens or token[0].isdigit():
            continue
        if term in content_terms(token) and token not in topic_words:
            topic_words.append(token)
    return CompareTargets(doc_a=targets[0], doc_b=targets[1], topic=" ".join(topic_words), same_family=same_family)


def resolve_from_ids(doc_a: str, doc_b: str, topic: str | None, scope: AccessScope) -> CompareTargets | None:
    a, b = scope.documents.get(doc_a), scope.documents.get(doc_b)
    if a is None or b is None or a.doc_id == b.doc_id:
        return None
    return CompareTargets(doc_a=a, doc_b=b, topic=(topic or "").strip(), same_family=a.family_id == b.family_id)


def status_note(doc: DocumentMetadata) -> str | None:
    if doc.lifecycle == LC_CURRENT:
        return None
    if doc.lifecycle == LC_DRAFT:
        return f"{doc.label} is a DRAFT: not approved and not in force."
    if doc.lifecycle == LC_UNKNOWN:
        return f"Version status unknown: {doc.label} has no recorded approval status."
    if doc.lifecycle == LC_CONFLICT:
        return f"Version conflict: {doc.lifecycle_note}."
    return f"{doc.label} is {doc.lifecycle.replace('_', ' ')} ({doc.lifecycle_note})."
