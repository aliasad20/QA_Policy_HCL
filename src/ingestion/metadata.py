"""Metadata extraction (FR-01): title, version, effective date, status, owner, supersession.

Rules:
* values are read from the document itself where it states them;
* governance fields supplied by the admin at upload (or in the manifest) take precedence,
  and a disagreement with the document is recorded as a warning;
* anything that cannot be found is stored as 'unknown'. Nothing is guessed, and no LLM is
  involved, so a version or effective date can never be invented.
"""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from src.core.access_control import UNCLASSIFIED, VISIBILITY_LABELS, normalise_visibility
from src.ingestion.loader import LoadedDocument
from src.schemas.document import STATUS_APPROVED, STATUS_DRAFT, STATUS_SUPERSEDED, UNKNOWN, DocumentMetadata

HEADER_LINES = 45

_KEY = r"^\W{0,3}(?:%s)\s*[:\-–]\s*(.+?)\s*$"
_PATTERNS = {
    "title": re.compile(_KEY % r"Title|Document Title|Policy Title|Policy Name|Document Name|name", re.IGNORECASE),
    "version": re.compile(r"^\W{0,3}(?:Version|Ver|Revision|Rev)\.?\s*(?:No\.?|Number)?\s*[:\-–]?\s*v?(\d+(?:\.\d+){0,2})\b", re.IGNORECASE),
    "effective_date": re.compile(_KEY % r"Effective Date|Effective From|Date Effective|Effective", re.IGNORECASE),
    "status": re.compile(_KEY % r"Status|Approval Status|Document Status", re.IGNORECASE),
    "supersedes": re.compile(_KEY % r"Supersedes|Replaces", re.IGNORECASE),
    "owner": re.compile(_KEY % r"Policy Owner|Document Owner|Owner", re.IGNORECASE),
    "reference_code": re.compile(_KEY % r"Document ID|Doc ID|Policy ID|Document No\.?|Reference", re.IGNORECASE),
    "classification": re.compile(_KEY % r"Classification|Visibility|Confidentiality", re.IGNORECASE),
}

_STATUS_WORDS = {
    STATUS_APPROVED: ("approved", "active", "in force", "published", "final"),
    STATUS_DRAFT: ("draft", "proposed", "under review", "pending approval", "for consultation"),
    STATUS_SUPERSEDED: ("superseded", "retired", "withdrawn", "obsolete", "archived", "replaced"),
}
_DATE_FORMATS = ("%Y-%m-%d", "%d %B %Y", "%d %b %Y", "%B %d, %Y", "%b %d, %Y", "%B %d %Y", "%b %d %Y", "%d-%b-%Y", "%d-%B-%Y")
_NOT_A_TITLE = re.compile(
    r"^(?:\d{1,2}[.)]\s|[-*•]\s|(?:document id|doc id|policy id|reference|version|ver|revision|effective|status|supersedes|"
    r"replaces|policy owner|document owner|owner|classification|visibility|confidentiality|notice|acronym|satisfies|"
    r"date|author|prepared by|approved by|majorrevisions|comment|tsc)\b[^:]{0,20}:)", re.IGNORECASE)
_VERSION_IN_NAME = re.compile(r"(?:^|[\s_\-(])v(?:ersion)?[\s_\-]?(\d+(?:[._]\d+){0,2})(?=$|[\s_\-).])", re.IGNORECASE)


def parse_date(raw: str) -> tuple[str, str | None]:
    """Return (ISO date or 'unknown', warning). Ambiguous numeric dates are not guessed."""
    text = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", raw.strip().rstrip(".")).strip()
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date().isoformat(), None
        except ValueError:
            continue
    match = re.fullmatch(r"(\d{1,2})[/.](\d{1,2})[/.](\d{4})", text)
    if match:
        first, second, year = int(match.group(1)), int(match.group(2)), int(match.group(3))
        if first > 12 >= second:
            return f"{year:04d}-{second:02d}-{first:02d}", None
        if second > 12 >= first:
            return f"{year:04d}-{first:02d}-{second:02d}", None
        return UNKNOWN, f"Effective date '{raw.strip()}' is ambiguous (day/month order); stored as unknown"
    return UNKNOWN, f"Effective date '{raw.strip()}' could not be parsed; stored as unknown"


def parse_status(raw: str) -> str:
    text = raw.strip().lower()
    for status, words in _STATUS_WORDS.items():
        if any(text.startswith(w) or f" {w}" in f" {text}" for w in words):
            return status
    return UNKNOWN


def normalise_version(raw: str) -> str:
    return raw.strip().lstrip("vV").replace("_", ".")


def version_key(version: str) -> tuple[int, ...] | None:
    """'2' and '2.0' compare equal; returns None for unknown / non-numeric versions."""
    if not version or version == UNKNOWN or not re.fullmatch(r"\d+(?:\.\d+)*", version):
        return None
    parts = [int(p) for p in version.split(".")]
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def _clean_title(title: str) -> str:
    title = _VERSION_IN_NAME.sub(" ", title)
    return " ".join(title.replace("*", "").replace("#", "").split())


def extract_metadata(loaded: LoadedDocument, admin: dict | None = None, ingested_by: str = "") -> DocumentMetadata:
    """Build registry metadata from the document header plus admin-supplied governance fields."""
    admin = {k: v for k, v in (admin or {}).items() if v not in (None, "")}
    header = [line for _, line in loaded.lines[:HEADER_LINES]]
    found: dict[str, str] = {}
    for line in header:
        for name, pattern in _PATTERNS.items():
            if name not in found:
                match = pattern.match(line)
                if match:
                    found[name] = match.group(1).strip()

    provenance: dict[str, str] = {}
    warnings: list[str] = []

    def pick(name: str, document_value: str | None, default: str = UNKNOWN) -> str:
        admin_value = admin.get(name)
        if admin_value is not None:
            if document_value and str(document_value).lower() != str(admin_value).lower():
                warnings.append(f"{name}: admin value '{admin_value}' differs from the document's '{document_value}'; admin value used")
            provenance[name] = "admin"
            return str(admin_value)
        if document_value:
            provenance[name] = "document"
            return document_value
        provenance[name] = "unknown"
        return default

    # title: explicit key, else a plausible first line, else the file name
    doc_title = found.get("title")
    title_source = "document"
    if not doc_title:
        plain = [l.lstrip("# ").strip() for l in header if l.strip() and not l.strip().startswith("---")]
        plain = [l for l in plain if l and len(l) <= 90 and not l.endswith(".") and not _NOT_A_TITLE.match(l)]
        # prefer a normally-cased line: an all-caps first line is usually the organisation banner
        first = next((l for l in plain[:4] if not l.isupper()), plain[0] if plain else "")
        if first:
            doc_title, title_source = (first.title() if first.isupper() else first), "document (first line)"
        else:
            doc_title, title_source = loaded.path.stem.replace("_", " ").replace("-", " ").title(), "filename"
    title = _clean_title(admin.get("title") or doc_title)
    provenance["title"] = "admin" if admin.get("title") else title_source

    # version: document header, else the title line, else the file name
    doc_version = found.get("version")
    version_source = "document"
    if not doc_version:
        for candidate, source in ((doc_title, "document (title)"), (loaded.path.stem, "filename")):
            match = _VERSION_IN_NAME.search(candidate)
            if match:
                doc_version, version_source = match.group(1), source
                break
    version = normalise_version(pick("version", doc_version))
    if provenance["version"] == "document":
        provenance["version"] = version_source

    effective_date = UNKNOWN
    raw_date = admin.get("effective_date") or found.get("effective_date")
    if raw_date:
        effective_date, date_warning = parse_date(str(raw_date))
        if date_warning:
            warnings.append(date_warning)
    provenance["effective_date"] = ("admin" if admin.get("effective_date") else "document") if effective_date != UNKNOWN else "unknown"

    status = pick("status", parse_status(found["status"]) if "status" in found else None)
    if status not in (STATUS_APPROVED, STATUS_DRAFT, STATUS_SUPERSEDED):
        status = UNKNOWN

    owner = pick("owner", found.get("owner"))
    supersedes = pick("supersedes", found.get("supersedes"), default="")
    reference_code = found.get("reference_code", "")

    # visibility: admin label wins; else the document's classification line; else fail closed
    document_visibility = normalise_visibility(found.get("classification"))
    admin_visibility = admin.get("visibility")
    if admin_visibility is not None:
        visibility = normalise_visibility(str(admin_visibility))
        if visibility is None:
            raise ValueError(f"Unknown visibility label '{admin_visibility}'. Use one of {VISIBILITY_LABELS}")
        provenance["visibility"] = "admin"
        if document_visibility and document_visibility != visibility:
            warnings.append(f"visibility: admin label '{visibility}' differs from the document's classification "
                            f"'{found.get('classification')}'; admin label used")
    elif document_visibility:
        visibility, provenance["visibility"] = document_visibility, "document"
    else:
        visibility, provenance["visibility"] = UNCLASSIFIED, "unknown"
        warnings.append("No visibility label supplied or recognised; document is restricted to policy admins until classified")

    family_id = slugify(str(admin.get("family_id") or title))
    provenance["family_id"] = "admin" if admin.get("family_id") else "derived from title"
    if version != UNKNOWN:
        doc_id = f"{family_id}-v{version}"
    else:
        doc_id = f"{family_id}-unversioned-{loaded.content_hash[:8]}"

    if version == UNKNOWN:
        warnings.append("Version not stated in the document or by the admin")
    if effective_date == UNKNOWN and not any("Effective date" in w for w in warnings):
        warnings.append("Effective date not stated in the document or by the admin")
    if status == UNKNOWN:
        warnings.append("Approval status not stated in the document or by the admin")

    return DocumentMetadata(
        doc_id=doc_id,
        family_id=family_id,
        title=title,
        version=version,
        effective_date=effective_date,
        status=status,
        visibility=visibility,
        supersedes=supersedes,
        owner=owner,
        reference_code=reference_code,
        doc_type=str(admin.get("doc_type", "policy")),
        source=str(admin.get("source", "uploaded")),
        issuer=str(admin.get("issuer", UNKNOWN)),
        license=str(admin.get("license", "")),
        source_url=str(admin.get("source_url", "")),
        source_file=loaded.path.name,
        file_type=loaded.file_type,
        content_hash=loaded.content_hash,
        provenance=provenance,
        warnings=warnings,
        ingested_at=datetime.now().astimezone().isoformat(timespec="seconds"),
        ingested_by=ingested_by,
    )
