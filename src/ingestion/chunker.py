"""Split documents into retrievable chunks (FR-02).

Two strategies, compared in the evaluation:

  section (config B)  one chunk per numbered section or appendix, split at clause boundaries when
                      longer than `max_words`. Every chunk keeps its section id, title and pages,
                      which is what makes citations like "Travel Policy v2.0, section 4, p. 4" possible.
  fixed   (config A)  windows of N whitespace tokens with overlap, ignoring structure (baseline).

Layout handling (real documents are messy):
  * lines a PDF or text export wrapped mid-sentence are re-joined;
  * a contents page is dropped: its entries look like headings but no body text follows them;
  * numbered headings must read "N. Title", "Section N Title" or "Appendix X: Title", so table cells
    such as "1 January 2023" are not mistaken for headings;
  * documents with no numbered headings fall back to short unpunctuated lines as headings.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from src.core.text import split_sentences
from src.ingestion.loader import Page

_NUMBERED = re.compile(r"^(?:[Ss]ection\s+)?(\d{1,2})\.?\s+([A-Z][^|]*?)\s*$")
_APPENDIX = re.compile(r"^Appendix\s+([A-Z])\s*[:.\-–]\s*(.+?)\s*$")
_MARKDOWN = re.compile(r"^#{1,3}\s+(.+?)\s*$")
_CLAUSE = re.compile(r"^(?:\d{1,2}|[A-Z])\.\d{1,2}\b")
_TOC_LEADER = re.compile(r"\.{4,}\s*\d+\s*$")
_TERMINAL = (".", ":", ";", "!", "?")

FRONT_MATTER = "Front matter"


@dataclass
class ChunkDraft:
    text: str
    section: str | None
    section_title: str | None
    page_start: int | None
    page_end: int | None

    @property
    def words(self) -> int:
        return len(self.text.split())


@dataclass
class _Line:
    text: str
    page: int | None
    page_end: int | None
    indented: bool
    blank_before: bool


def contextualize(title: str, section_title: str | None, text: str) -> str:
    """Text that is embedded and keyword-indexed: the chunk plus the names it belongs to, so a
    query for 'travel claims' can match a clause that only says 'claims'."""
    head = f"{title} | {section_title}" if section_title else title
    return f"{head}\n{text}"


# --- line handling -----------------------------------------------------------------------------

def _raw_lines(pages: list[Page]) -> list[_Line]:
    out: list[_Line] = []
    for page in pages:
        blank = True
        for raw in page.text.splitlines():
            if not raw.strip():
                blank = True
                continue
            out.append(_Line(re.sub(r"\s+", " ", raw.strip()), page.number, page.number, raw[:1].isspace(), blank))
            blank = False
    return out


def _numbered_heading(text: str) -> tuple[str, str] | None:
    if _CLAUSE.match(text) or " | " in text:
        return None
    m = _APPENDIX.match(text)
    if m:
        return m.group(1), m.group(2).strip()
    m = _MARKDOWN.match(text)
    if m:
        number = re.match(r"(\d{1,2})\.?\s", m.group(1))
        return (number.group(1) if number else None), m.group(1).strip()
    m = _NUMBERED.match(text)
    if m and ("." in text[: len(m.group(1)) + 1] or text.lower().startswith("section")):
        title = m.group(2).strip()
        if not title.endswith(_TERMINAL) and len(title.split()) <= 12:
            return m.group(1), title
    return None


def _structural(text: str) -> bool:
    return bool(_numbered_heading(text) or _CLAUSE.match(text) or " | " in text or _TOC_LEADER.search(text))


def _merge_wrapped(lines: list[_Line]) -> list[_Line]:
    merged: list[_Line] = []
    for ln in lines:
        prev = merged[-1] if merged else None
        if (prev and not ln.blank_before and not prev.text.endswith(_TERMINAL) and not _structural(ln.text)
                and not _numbered_heading(prev.text) and " | " not in prev.text
                and (ln.indented or len(prev.text) >= 50 or ln.text[:1].islower())):
            prev.text = f"{prev.text} {ln.text}"
            prev.page_end = ln.page_end
        else:
            merged.append(_Line(ln.text, ln.page, ln.page_end, ln.indented, ln.blank_before))
    return [ln for ln in merged if not _TOC_LEADER.search(ln.text)]


def _plain_heading(ln: _Line) -> bool:
    words = ln.text.split()
    return (1 <= len(words) <= 8 and ln.text[:1].isupper() and not ln.text.endswith(_TERMINAL)
            and ":" not in ln.text and " | " not in ln.text)


def _find_headings(lines: list[_Line]) -> dict[int, tuple[str | None, str]]:
    """Index -> (section id, title). A candidate counts only if body text follows it, which drops
    contents pages (consecutive heading-like lines with nothing in between)."""
    candidates = {i: h for i, ln in enumerate(lines) if (h := _numbered_heading(ln.text))}
    if not candidates:   # unnumbered document: short title-like lines
        candidates = {i: (None, ln.text) for i, ln in enumerate(lines) if _plain_heading(ln)}
    return {i: h for i, h in candidates.items() if i + 1 < len(lines) and (i + 1) not in candidates}


# --- section-aware strategy ---------------------------------------------------------------------

@dataclass
class _Section:
    section: str | None
    title: str | None
    heading: _Line | None
    body: list[_Line]


def _sections(pages: list[Page]) -> list[_Section]:
    lines = _merge_wrapped(_raw_lines(pages))
    headings = _find_headings(lines)
    sections: list[_Section] = []
    current = _Section(None, FRONT_MATTER, None, [])
    candidate_ids = {i for i, ln in enumerate(lines) if _numbered_heading(ln.text)}
    for i, ln in enumerate(lines):
        if i in headings:
            if current.body:
                sections.append(current)
            sid, title = headings[i]
            current = _Section(sid, title, ln, [])
        elif i in candidate_ids:
            continue                                  # contents-page entry: no body follows it
        else:
            current.body.append(ln)
    if current.body:
        sections.append(current)
    return sections


def _units(body: list[_Line], max_words: int) -> list[list[_Line]]:
    """Clauses, paragraphs and table rows, with any single over-long unit split by sentence."""
    out: list[list[_Line]] = []
    for ln in body:
        if len(ln.text.split()) <= max_words:
            out.append([ln])
            continue
        for sentence in split_sentences(ln.text):
            out.append([_Line(sentence, ln.page, ln.page_end, False, False)])
    return out


def chunk_by_section(pages: list[Page], max_words: int = 180) -> list[ChunkDraft]:
    drafts: list[ChunkDraft] = []
    for sec in _sections(pages):
        header = sec.heading.text if sec.heading else None
        budget = max_words - (len(header.split()) + 1 if header else 0)
        parts: list[list[_Line]] = [[]]
        for unit in _units(sec.body, budget):
            unit_words = sum(len(u.text.split()) for u in unit)
            used = sum(len(u.text.split()) for u in parts[-1])
            if parts[-1] and used + unit_words > budget:
                parts.append([])
            parts[-1].extend(unit)
        for n, part in enumerate(parts):
            lines = ([sec.heading] if sec.heading and n == 0 else []) + part
            head = [] if not header else [header if n == 0 else f"{header} (continued)"]
            pages_seen = [p for ln in lines for p in (ln.page, ln.page_end) if p is not None]
            drafts.append(ChunkDraft(
                text="\n".join(head + [ln.text for ln in part]),
                section=sec.section,
                section_title=sec.title,
                page_start=min(pages_seen) if pages_seen else None,
                page_end=max(pages_seen) if pages_seen else None,
            ))
    return drafts


# --- fixed-window strategy (baseline) -------------------------------------------------------------

def chunk_fixed(pages: list[Page], size: int = 500, overlap: int = 50) -> list[ChunkDraft]:
    """Naive baseline: windows of `size` whitespace tokens. A chunk is labelled with the section
    in which it starts, which is often not where the cited fact is."""
    words: list[tuple[str, int | None, str | None, str | None]] = []
    for sec in _sections(pages):
        lines = ([sec.heading] if sec.heading else []) + sec.body
        for ln in lines:
            words += [(w, ln.page, sec.section, sec.title) for w in ln.text.split()]
    drafts: list[ChunkDraft] = []
    step = max(1, size - overlap)
    for start in range(0, len(words), step):
        window = words[start:start + size]
        pages_seen = [w[1] for w in window if w[1] is not None]
        drafts.append(ChunkDraft(" ".join(w[0] for w in window), window[0][2], window[0][3],
                                 min(pages_seen) if pages_seen else None, max(pages_seen) if pages_seen else None))
        if start + size >= len(words):
            break
    return drafts
