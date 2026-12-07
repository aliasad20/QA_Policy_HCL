"""Extract title, version, effective date, approval status, classification and reference (FR-01).

Rule: a value is taken from what the uploader typed or from what the document states. Anything
else is stored as "unknown" with a warning. Nothing is inferred by an LLM or guessed from the
filename (except the title, which falls back to the filename with a warning).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from src.ingestion.loader import LoadedDocument

UNKNOWN = "unknown"
VISIBILITY_LEVELS = ("public", "internal", "restricted", "confidential")

_FIELD = r"^\s*{label}\s*[:\-]\s*(?P<value>.+?)\s*$"
_PATTERNS = {
    "title": re.compile(_FIELD.format(label=r"(?:document\s+)?title"), re.I | re.M),
    "version": re.compile(_FIELD.format(label=r"version(?:\s*(?:no\.?|number))?"), re.I | re.M),
    "effective": re.compile(_FIELD.format(label=r"effective(?:\s+(?:date|from))?"), re.I | re.M),
    "status": re.compile(_FIELD.format(label=r"(?:approval\s+|document\s+)?status"), re.I | re.M),
    "classification": re.compile(_FIELD.format(label=r"classification"), re.I | re.M),
    "reference": re.compile(_FIELD.format(label=r"(?:document\s+)?ref(?:erence)?(?:\s*(?:no\.?|number))?"),
                            re.I | re.M),
}
_VERSION_VALUE = re.compile(r"^v?(\d+(?:\.\d+){0,3})$", re.I)
_APPROVED = {"approved", "final", "published", "active", "in force", "issued"}
_DRAFT = {"draft", "under review", "for consultation", "proposed", "pending approval", "in review"}


@dataclass
class DocumentMetadata:
    title: str
    family: str
    version: str
    effective_date: str
    approval: str
    classification: str
    reference: str


def _first(name: str, text: str) -> str | None:
    match = _PATTERNS[name].search(text)
    return match.group("value").strip() if match else None


def parse_date(raw: str) -> tuple[str, str | None]:
    """Return (ISO date or 'unknown', warning). Numeric dates where day and month could be
    swapped (01/03/2024) are refused rather than guessed."""
    value = raw.strip().rstrip(".")
    for fmt in ("%Y-%m-%d", "%d %B %Y", "%d %b %Y", "%B %d, %Y", "%b %d, %Y", "%B %d %Y", "%d-%b-%Y"):
        try:
            return datetime.strptime(value, fmt).date().isoformat(), None
        except ValueError:
            pass
    m = re.fullmatch(r"(\d{1,2})[/.](\d{1,2})[/.](\d{4})", value)
    if m:
        a, b, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            if a > 12 >= b:
                return datetime(year, b, a).date().isoformat(), None
            if b > 12 >= a:
                return datetime(year, a, b).date().isoformat(), None
        except ValueError:
            pass
        if a <= 12 and b <= 12 and a != b:
            return UNKNOWN, f"Effective date '{raw}' is ambiguous (day/month order); stored as unknown."
    return UNKNOWN, f"Effective date '{raw}' could not be parsed; stored as unknown."


def normalize_family(title: str) -> str:
    """Documents with the same family are versions of one policy: 'Travel Policy v2 (Draft)' and
    'Travel Policy' both become 'travel policy'."""
    text = title.lower()
    text = re.sub(r"\(.*?\)", " ", text)
    text = re.sub(r"\b(?:v|version)\s*\d+(?:\.\d+)*\b", " ", text)
    text = re.sub(r"\b(?:draft|final|approved)\b", " ", text)
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip() or UNKNOWN


def _plausible_title(line: str) -> bool:
    words = line.split()
    return 1 <= len(words) <= 12 and not line.endswith((".", ":")) and ":" not in line and "|" not in line


def extract_metadata(doc: LoadedDocument, overrides: dict | None = None) -> tuple[DocumentMetadata, list[str]]:
    """`overrides` are values the uploader entered explicitly; they win over the document text."""
    overrides = {k: v.strip() for k, v in (overrides or {}).items() if isinstance(v, str) and v.strip()}
    warnings: list[str] = []
    # Metadata lives on the cover / first page; read it before header/footer removal.
    head = "\n".join((doc.header_text or doc.pages[0].text).splitlines()[:60])

    # Title
    title = overrides.get("title") or _first("title", head)
    if not title and doc.embedded_title and not re.search(r"\.(docx?|pdf|txt)$|^untitled", doc.embedded_title, re.I):
        title = doc.embedded_title.strip()
    if not title:
        title = next((ln.strip() for ln in head.splitlines() if ln.strip() and _plausible_title(ln.strip())), None)
    if not title:
        title = Path(doc.filename).stem.replace("_", " ").strip().title()
        warnings.append("No title found in the document; the filename was used.")

    # Version
    version = overrides.get("version")
    if not version:
        raw = _first("version", head)
        match = _VERSION_VALUE.match(raw) if raw else None
        version = match.group(1) if match else None
        if raw and not match:
            warnings.append(f"Version '{raw}' is not a version number; stored as unknown.")
    if version:
        version = version.lstrip("vV")
    else:
        version = UNKNOWN
        warnings.append("Version not stated in the document; stored as unknown.")

    # Effective date
    raw_date = overrides.get("effective_date") or _first("effective", head)
    if raw_date:
        effective_date, problem = parse_date(raw_date)
        if problem:
            warnings.append(problem)
    else:
        effective_date = UNKNOWN
        warnings.append("Effective date not stated in the document; stored as unknown.")

    # Approval status
    raw_status = (overrides.get("approval") or _first("status", head) or "").lower()
    if raw_status in _APPROVED:
        approval = "approved"
    elif raw_status in _DRAFT:
        approval = "draft"
    else:
        approval = UNKNOWN
        warnings.append(f"Approval status '{raw_status}' not recognised; stored as unknown." if raw_status
                        else "Approval status not stated in the document; stored as unknown.")

    raw_class = (_first("classification", head) or "").lower()
    classification = raw_class if raw_class in VISIBILITY_LEVELS else UNKNOWN
    reference = overrides.get("reference") or _first("reference", head) or UNKNOWN
    family = normalize_family(overrides.get("family") or title)

    return DocumentMetadata(title, family, version, effective_date, approval, classification, reference), warnings


def check_visibility(visibility: str, classification: str) -> None:
    """An upload may be made *more* restrictive than the document's own label, never less."""
    from src.ingestion.loader import IngestionError

    if visibility not in VISIBILITY_LEVELS:
        raise IngestionError(f"Visibility must be one of {', '.join(VISIBILITY_LEVELS)}.")
    if classification in VISIBILITY_LEVELS and \
            VISIBILITY_LEVELS.index(visibility) < VISIBILITY_LEVELS.index(classification):
        raise IngestionError(f"The document is labelled '{classification}' but the upload visibility is "
                             f"'{visibility}'. Visibility cannot be lower than the document's classification.")
