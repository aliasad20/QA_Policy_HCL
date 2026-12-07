"""Load PDF, DOCX and plain-text / Markdown policy files (FR-01).

Every loader returns "logical lines": one clause, heading or paragraph per line, with
hard line wraps removed. Page numbers are kept for PDFs so citations can point at a page.
"""
from __future__ import annotations

import hashlib
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".txt", ".md"}

# A line that starts a new clause / list item / heading and must not be glued to the previous line.
_NEW_ITEM = re.compile(
    r"^\s*(?:#{1,6}\s|\d{1,2}(?:\.\d{1,2}){1,2}\.?\s+\S|\d{1,2}[.)]\s+[A-Z]|\(?[a-z]\)\s|[a-z]\.\s|[ivx]{1,4}\.\s|[-*•]\s|"
    r"(?:Section|SECTION|Article|ARTICLE|Appendix|APPENDIX|Annex|ANNEX)\s+[A-Z0-9]|[A-Z][A-Za-z /&-]{1,32}:\s)"
)
_WRAP_MIN_CHARS = 60  # a line shorter than this is not the wrapped part of a paragraph
_PAGE_FOOTER = re.compile(r"^(?:.{0,110}[|\-–]\s*)?Page\s+\d+(?:\s+of\s+\d+)?\s*$", re.IGNORECASE)


class UnsupportedDocument(ValueError):
    pass


@dataclass
class LoadedDocument:
    path: Path
    file_type: str
    pages: list[tuple[int | None, list[str]]] = field(default_factory=list)  # (page number, logical lines)
    content_hash: str = ""

    @property
    def lines(self) -> list[tuple[int | None, str]]:
        return [(page, line) for page, lines in self.pages for line in lines]

    @property
    def text(self) -> str:
        return "\n".join(line for _, line in self.lines)


def file_hash(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def merge_wrapped_lines(raw_lines: list[str]) -> list[str]:
    """Join hard-wrapped lines of one paragraph; keep headings, clauses and 'Key: value' lines apart."""
    merged: list[str] = []
    previous_raw = ""
    for raw in raw_lines:
        line = raw.strip()
        if not line:
            previous_raw = ""
            continue
        if merged and previous_raw and len(previous_raw) >= _WRAP_MIN_CHARS and not _NEW_ITEM.match(line):
            merged[-1] = f"{merged[-1]} {line}"
        else:
            merged.append(line)
        previous_raw = line
    return merged


def _load_text(path: Path) -> list[tuple[int | None, list[str]]]:
    text = path.read_text(encoding="utf-8", errors="replace")
    return [(None, merge_wrapped_lines(text.splitlines()))]


def _load_docx(path: Path) -> list[tuple[int | None, list[str]]]:
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    document = docx.Document(str(path))
    lines: list[str] = []
    for element in document.element.body.iterchildren():
        tag = element.tag.rsplit("}", 1)[-1]
        if tag == "p":
            paragraph = Paragraph(element, document)
            text = " ".join(paragraph.text.split())
            if not text:
                continue
            style = (paragraph.style.name or "") if paragraph.style is not None else ""
            match = re.match(r"Heading (\d)", style)
            if match:
                text = f"{'#' * int(match.group(1))} {text}"
            lines.append(text)
        elif tag == "tbl":
            for row in Table(element, document).rows:
                cells = [" ".join(cell.text.split()) for cell in row.cells]
                cells = [c for i, c in enumerate(cells) if c and (i == 0 or c != cells[i - 1])]  # merged cells repeat
                if cells:
                    lines.append(" | ".join(cells))
    return [(None, lines)]


def _load_pdf(path: Path) -> list[tuple[int | None, list[str]]]:
    import pymupdf

    pages: list[tuple[int | None, list[str]]] = []
    with pymupdf.open(str(path)) as pdf:
        for number, page in enumerate(pdf, start=1):
            blocks = [b for b in page.get_text("blocks") if b[6] == 0 and b[4].strip()]
            blocks.sort(key=lambda b: (round(b[1], 1), round(b[0], 1)))
            lines: list[str] = []
            for block in blocks:
                lines.extend(l for l in merge_wrapped_lines(block[4].splitlines()) if not _PAGE_FOOTER.match(l))
            pages.append((number, lines))
    return _strip_running_headers(pages)


def _strip_running_headers(pages: list[tuple[int | None, list[str]]]) -> list[tuple[int | None, list[str]]]:
    """Drop short lines that repeat on every page (running headers / footers such as 'Page 2 of 5')."""
    if len(pages) < 2:
        return pages

    def key(line: str) -> str:
        return re.sub(r"\d+", "#", line.strip().lower())

    counts = Counter(k for _, lines in pages for k in {key(l) for l in lines if len(l) <= 140})
    repeated = {k for k, n in counts.items() if n == len(pages)}
    return [(number, [l for l in lines if key(l) not in repeated]) for number, lines in pages]


def load_document(path: str | Path) -> LoadedDocument:
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        raise UnsupportedDocument(f"Unsupported file type '{suffix}'. Supported: {sorted(SUPPORTED_EXTENSIONS)}")
    if suffix == ".pdf":
        pages = _load_pdf(path)
    elif suffix == ".docx":
        pages = _load_docx(path)
    else:
        pages = _load_text(path)
    document = LoadedDocument(path=path, file_type=suffix.lstrip("."), pages=pages, content_hash=file_hash(path))
    if not document.text.strip():
        raise UnsupportedDocument(f"No extractable text in {path.name} (scanned PDFs need OCR, which is out of scope)")
    return document
