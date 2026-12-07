"""Section-aware chunking (FR-02).

Fixed-size windows cut policy clauses in half and lose the section a sentence belongs
to. Here a chunk is a whole section whenever it fits; longer sections are split on
clause boundaries with a small overlap. Every chunk keeps its section number, section
title, clause range and page span, which is what makes exact citations possible.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

from src.core.text import split_sentences
from src.ingestion.loader import LoadedDocument
from src.schemas.document import Chunk

_H_MARKDOWN = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")
_H_NUMBERED = re.compile(r"^(\d{1,2})\.\s+([A-Z][^.:;]{1,78})$")
_H_SECTION = re.compile(r"^(?:Section|SECTION|Article|ARTICLE)\s+(\d{1,2}[A-Z]?)\s*[:.\-–—]\s*(.{2,80})$")
_H_APPENDIX = re.compile(r"^((?:Appendix|APPENDIX|Annex|ANNEX)\s+[A-Z0-9]{1,3})\s*[:.\-–—]?\s*(.{0,80})$")
_H_LETTERED = re.compile(r"^[a-z]\.\s+\*([^*]{2,80})\*:?\s*$")       # "a. *Rotation requirements*"
_H_LETTERED_PLAIN = re.compile(r"^[a-z]\.\s+([A-Z][^.;]{2,60}?):?$")       # "a. Password protection"
_CLAUSE = re.compile(r"^(\d{1,2}(?:\.\d{1,2}){1,2})\.?\s")
_MAX_HEADING_WORDS = 10
PREAMBLE_TITLE = "Document header"


@dataclass
class _Section:
    number: str
    title: str
    lines: list[tuple[int | None, str]] = field(default_factory=list)


def _heading(line: str) -> tuple[int, str, str] | None:
    """Return (level, number, title) when the line is a heading."""
    stripped = line.strip()
    m = _H_MARKDOWN.match(stripped)
    if m:
        title = m.group(2).strip().strip("*").strip()
        numbered = re.match(r"^(\d{1,2})\.?\s+(.*)$", title)
        if numbered:
            return len(m.group(1)), numbered.group(1), numbered.group(2).strip()
        return len(m.group(1)), "", title
    m = _H_SECTION.match(stripped)
    if m:
        return 1, m.group(1), m.group(2).strip()
    m = _H_NUMBERED.match(stripped)
    if m and len(m.group(2).split()) <= _MAX_HEADING_WORDS:
        return 1, m.group(1), m.group(2).strip()
    m = _H_APPENDIX.match(stripped)
    if m and len(stripped.split()) <= _MAX_HEADING_WORDS:
        return 1, m.group(1), m.group(2).strip()
    m = _H_LETTERED.match(stripped)
    if m:
        return 2, "", m.group(1).strip().rstrip(":").strip()
    m = _H_LETTERED_PLAIN.match(stripped)
    if m and len(m.group(1).split()) <= 6:
        return 2, "", m.group(1).strip()
    letters = [c for c in stripped if c.isalpha()]
    if len(letters) >= 4 and stripped.isupper() and len(stripped) <= 60 and not stripped.endswith((".", ":", ",")) \
            and len(stripped.split()) <= _MAX_HEADING_WORDS:
        return 1, "", stripped.title()
    return None


def _split_sections(lines: list[tuple[int | None, str]]) -> list[_Section]:
    sections: list[_Section] = [_Section("0", PREAMBLE_TITLE)]
    parent_title = ""
    seen = 0
    for page, line in lines:
        if not line.strip() or set(line.strip()) <= {"-", "=", "_", "*"}:
            continue
        seen += 1
        heading = _heading(line)
        # An all-caps banner in the first lines (organisation name) belongs to the document header.
        if heading and seen <= 3 and line.strip().isupper() and not _H_MARKDOWN.match(line.strip()):
            heading = None
        if heading:
            level, number, title = heading
            if level <= 1:
                parent_title = title
            elif parent_title and not number:
                title = f"{parent_title} / {title}"
            sections.append(_Section(number, title))
            continue
        sections[-1].lines.append((page, line.strip()))
    return [s for s in sections if s.lines]


def _words(text: str) -> int:
    return len(text.split())


def _split_long_line(page: int | None, line: str, max_words: int) -> list[tuple[int | None, str]]:
    if _words(line) <= max_words:
        return [(page, line)]
    parts: list[tuple[int | None, str]] = []
    current: list[str] = []
    for sentence in split_sentences(line):
        if current and _words(" ".join(current + [sentence])) > max_words:
            parts.append((page, " ".join(current)))
            current = []
        current.append(sentence)
    if current:
        parts.append((page, " ".join(current)))
    return parts


def chunk_document(loaded: LoadedDocument, doc_id: str, max_words: int = 260, overlap_words: int = 40) -> list[Chunk]:
    chunks: list[Chunk] = []

    def emit(section: _Section, block: list[tuple[int | None, str]]) -> None:
        text = "\n".join(line for _, line in block)
        clauses = [m.group(1) for m in (_CLAUSE.match(line) for _, line in block) if m]
        clause_range = clauses[0] if len(clauses) == 1 else (f"{clauses[0]}-{clauses[-1]}" if clauses else "")
        pages = [p for p, _ in block if p is not None]
        order = len(chunks)
        chunks.append(Chunk(
            chunk_id=f"{doc_id}__c{order:03d}",
            doc_id=doc_id,
            ord=order,
            section_number=section.number if section.number != "0" else "",
            section_title=section.title,
            clause_range=clause_range,
            page_start=min(pages) if pages else None,
            page_end=max(pages) if pages else None,
            text=text,
            n_words=_words(text),
            content_hash=hashlib.sha256(text.encode("utf-8")).hexdigest()[:16],
        ))

    for section in _split_sections(loaded.lines):
        lines = [part for page, line in section.lines for part in _split_long_line(page, line, max_words)]
        block: list[tuple[int | None, str]] = []
        for item in lines:
            if block and _words("\n".join(l for _, l in block)) + _words(item[1]) > max_words:
                emit(section, block)
                tail = block[-1]
                block = [tail] if _words(tail[1]) <= overlap_words else []
            block.append(item)
        if block:
            emit(section, block)
    return chunks


def embedding_text(title: str, version: str, chunk: Chunk) -> str:
    """Text that is embedded / keyword-indexed: the passage plus its document and section context."""
    return f"{title} (version {version}) | {chunk.section_label}\n{chunk.text}"
