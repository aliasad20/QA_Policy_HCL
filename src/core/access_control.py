"""Role-to-visibility mapping and permission checks (FR-07).

Every document carries exactly one visibility label. A role can see a document only
if the label is in the role's allowed set. This check is deterministic Python and is
applied *before* retrieval, so restricted passages never reach the search results,
the LLM context, the answer or the audit trail of an unauthorised user.
"""
from __future__ import annotations

# Visibility labels a document can carry.
INTERNAL = "internal"                    # all authenticated staff
HR_CONFIDENTIAL = "hr_confidential"      # HR administrators
AUDIT_RESTRICTED = "audit_restricted"    # auditors
DRAFT_RESTRICTED = "draft_restricted"    # unapproved drafts, Policy Office only
UNCLASSIFIED = "restricted_unclassified" # no label supplied: fail closed until an admin classifies it

VISIBILITY_LABELS = (INTERNAL, HR_CONFIDENTIAL, AUDIT_RESTRICTED, DRAFT_RESTRICTED, UNCLASSIFIED)

ROLE_VISIBILITY: dict[str, frozenset[str]] = {
    "employee": frozenset({INTERNAL}),
    "auditor": frozenset({INTERNAL, AUDIT_RESTRICTED}),
    "hr_admin": frozenset({INTERNAL, HR_CONFIDENTIAL}),
    "policy_admin": frozenset(VISIBILITY_LABELS),
}

ROLES = tuple(ROLE_VISIBILITY)
UPLOAD_ROLES = frozenset({"policy_admin"})
REVIEWER_ROLES = frozenset({"auditor", "policy_admin"})

# How a "Classification:" line inside a document maps to a label. Unknown text is NOT guessed.
CLASSIFICATION_ALIASES = {
    "internal": INTERNAL,
    "internal use": INTERNAL,
    "internal use only": INTERNAL,
    "all employees": INTERNAL,
    "public": INTERNAL,
    "hr confidential": HR_CONFIDENTIAL,
    "confidential hr": HR_CONFIDENTIAL,
    "hr restricted": HR_CONFIDENTIAL,
    "audit restricted": AUDIT_RESTRICTED,
    "restricted audit": AUDIT_RESTRICTED,
    "internal audit only": AUDIT_RESTRICTED,
    "draft": DRAFT_RESTRICTED,
    "draft restricted": DRAFT_RESTRICTED,
    "draft policy office only": DRAFT_RESTRICTED,
}


def allowed_visibilities(role: str) -> frozenset[str]:
    """Unknown roles get nothing (fail closed)."""
    return ROLE_VISIBILITY.get(role, frozenset())


def can_view(role: str, visibility: str) -> bool:
    return visibility in allowed_visibilities(role)


def can_view_all(role: str, visibilities) -> bool:
    return all(can_view(role, v) for v in visibilities)


def can_upload(role: str) -> bool:
    return role in UPLOAD_ROLES


def can_review(role: str) -> bool:
    return role in REVIEWER_ROLES


def normalise_visibility(label: str | None) -> str | None:
    """Map free text to a known label, or None when it is not recognised."""
    if not label:
        return None
    key = " ".join(label.lower().replace("-", " ").replace("_", " ").replace("–", " ").split())
    if key.replace(" ", "_") in VISIBILITY_LABELS:
        return key.replace(" ", "_")
    return CLASSIFICATION_ALIASES.get(key)
