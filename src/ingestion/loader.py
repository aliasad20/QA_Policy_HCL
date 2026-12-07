"""Load PDF, DOCX and TXT files into page-tagged text (FR-01).

Validation happens here, before anything is stored: extension, size, file signature and the
presence of extractable text.
"""
from __future__ import annotations

import io
import re
import zipfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

SUPPORTED = {".pdf": "pdf", ".docx": "docx", ".txt": "txt"}


class IngestionError(ValueError):
    """The file cannot be ingested; the message is safe to show to the uploader."""


@dataclass
class Page:
    number: int | None        # 1-based for PDFs (and TXT with form feeds); None when the format has no pages
    text: str


@dataclass
class LoadedDocument:
    filename: str
    fmt: str
    pages: list[Page]
    embedded_title: str | None = None
    num_pages: int | None = None
    header_text: str = ""     # raw first page, before header/footer removal: metadata is read from here

    @property
    def text(self) -> str:
        return "\n".join(p.text for p in self.pages)


def load_document(data: bytes, filename: str, max_bytes: int = 20 * 1024 * 1024) -> LoadedDocument:
    ext = Path(filename).suffix.lower()
    if ext not in SUPPORTED:
        raise IngestionError(f"Unsupported file type {ext or '(none)'}; upload PDF, DOCX or TXT.")
    if not data:
        raise IngestionError("The file is empty.")
    if len(data) > max_bytes:
        raise IngestionError(f"The file is larger than the {max_bytes // (1024 * 1024)} MB limit.")

    fmt = SUPPORTED[ext]
    loader = {"pdf": _load_pdf, "docx": _load_docx, "txt": _load_txt}[fmt]
    doc = loader(data, filename)
    if len(re.sub(r"\s", "", doc.text)) < 20:
        raise IngestionError("No extractable text found. Scanned documents need OCR, which is not supported.")
    return doc


# --- PDF -------------------------------------------------------------------------------------

def _load_pdf(data: bytes, filename: str) -> LoadedDocument:
    import pymupdf

    if not data.startswith(b"%PDF-"):
        raise IngestionError("The file has a .pdf extension but is not a PDF.")
    try:
        pdf = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:  # malformed file
        raise IngestionError("The PDF could not be opened.") from exc
    with pdf:
        if pdf.needs_pass:
            raise IngestionError("The PDF is password-protected.")
        pages = [Page(i + 1, page.get_text("text", sort=True)) for i, page in enumerate(pdf)]
        title = (pdf.metadata or {}).get("title") or None
    return LoadedDocument(filename, "pdf", strip_running_lines(pages), title, len(pages), pages[0].text)


def _digits_masked(line: str) -> str:
    return re.sub(r"\d+", "#", line.strip().lower())


def strip_running_lines(pages: list[Page], min_share: float = 0.6) -> list[Page]:
    """Remove page headers and footers: lines that recur on most pages. Digits are masked so
    'Page 3 of 9' and 'Page 4 of 9' count as the same line."""
    if len(pages) < 3:
        return pages
    counts = Counter()
    for page in pages:
        counts.update({_digits_masked(line) for line in page.text.splitlines() if line.strip()})
    running = {line for line, n in counts.items() if n >= min_share * len(pages)}
    return [Page(p.number, "\n".join(line for line in p.text.splitlines()
                                     if _digits_masked(line) not in running)) for p in pages]


# --- DOCX ------------------------------------------------------------------------------------

def _load_docx(data: bytes, filename: str) -> LoadedDocument:
    import docx
    from docx.table import Table

    if not data.startswith(b"PK"):
        raise IngestionError("The file has a .docx extension but is not a Word document.")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if "word/document.xml" not in z.namelist():
                raise IngestionError("The file is not a Word document.")
        document = docx.Document(io.BytesIO(data))
    except IngestionError:
        raise
    except Exception as exc:
        raise IngestionError("The Word document could not be opened.") from exc

    lines: list[str] = []
    for block in document.iter_inner_content():      # paragraphs and tables in reading order
        if isinstance(block, Table):
            for row in block.rows:
                cells = list(dict.fromkeys(c.text.strip() for c in row.cells))  # merged cells repeat
                lines.append(" | ".join(cells))
            lines.append("")
        else:
            lines.append(block.text.replace("\t", " "))
    title = document.core_properties.title or None
    # Word paginates at render time, so a DOCX has no fixed page numbers to cite.
    text = "\n".join(lines)
    return LoadedDocument(filename, "docx", [Page(None, text)], title, None, text)


# --- TXT -------------------------------------------------------------------------------------

def _load_txt(data: bytes, filename: str) -> LoadedDocument:
    if b"\x00" in data[:4096]:
        raise IngestionError("The file has a .txt extension but contains binary data.")
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:  # pragma: no cover - cp1252 decodes almost anything
        raise IngestionError("The text file encoding is not supported.")
    text = text.replace("\r\n", "\n")
    if "\f" in text:                                  # form feeds mark pages in text exports
        pages = [Page(i + 1, t) for i, t in enumerate(text.split("\f"))]
        return LoadedDocument(filename, "txt", strip_running_lines(pages), None, len(pages), pages[0].text)
    return LoadedDocument(filename, "txt", [Page(None, text)], None, None, text)
