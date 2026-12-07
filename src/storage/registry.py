"""Document registry (SQLite): the source of truth for document metadata, version status and the
text of every chunk. The vector index stores only what search filters on; everything else is
joined from here at query time, so a version change never requires re-indexing.
"""
from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from src.storage.db import init_schema, read, transaction

UNKNOWN = "unknown"

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS documents (
    doc_id         TEXT PRIMARY KEY,
    title          TEXT NOT NULL,
    family         TEXT NOT NULL,                 -- documents in one family are versions of each other
    version        TEXT NOT NULL,                 -- as stated, or 'unknown'
    effective_date TEXT NOT NULL,                 -- ISO date, or 'unknown'
    approval       TEXT NOT NULL CHECK (approval IN ('approved', 'draft', 'unknown')),
    status         TEXT NOT NULL CHECK (status IN ('current', 'superseded', 'draft', 'pending', 'unknown')),
    superseded_by  TEXT,
    visibility     TEXT NOT NULL CHECK (visibility IN ('public', 'internal', 'restricted', 'confidential')),
    classification TEXT NOT NULL,                 -- label printed in the document, or 'unknown'
    reference      TEXT NOT NULL,                 -- document reference printed in the document, or 'unknown'
    owner          TEXT NOT NULL,
    filename       TEXT NOT NULL,
    file_path      TEXT NOT NULL,
    content_hash   TEXT NOT NULL UNIQUE,          -- sha256 of the original file: duplicates and replay
    num_pages      INTEGER,
    num_chunks     INTEGER NOT NULL DEFAULT 0,
    uploaded_by    TEXT NOT NULL,
    uploaded_at    TEXT NOT NULL,
    warnings       TEXT NOT NULL DEFAULT '[]'     -- JSON list: unknown or unparseable metadata
);
CREATE INDEX IF NOT EXISTS idx_documents_family ON documents (family);

CREATE TABLE IF NOT EXISTS chunks (
    chunk_id      TEXT PRIMARY KEY,
    doc_id        TEXT NOT NULL REFERENCES documents (doc_id) ON DELETE CASCADE,
    ord           INTEGER NOT NULL,
    section       TEXT,
    section_title TEXT,
    page_start    INTEGER,
    page_end      INTEGER,
    text          TEXT NOT NULL,
    visibility    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chunks_doc ON chunks (doc_id);
CREATE INDEX IF NOT EXISTS idx_chunks_visibility ON chunks (visibility);
"""


@dataclass
class DocumentRecord:
    doc_id: str
    title: str
    family: str
    version: str
    effective_date: str
    approval: str
    status: str
    visibility: str
    classification: str
    reference: str
    owner: str
    filename: str
    file_path: str
    content_hash: str
    uploaded_by: str
    uploaded_at: str
    superseded_by: str | None = None
    num_pages: int | None = None
    num_chunks: int = 0
    warnings: list[str] = field(default_factory=list)

    @property
    def label(self) -> str:
        """How the document is named in citations, e.g. 'Travel Policy v2.0'."""
        return self.title if self.version == UNKNOWN else f"{self.title} v{self.version}"


@dataclass
class ChunkRecord:
    chunk_id: str
    doc_id: str
    ord: int
    text: str
    visibility: str
    section: str | None = None
    section_title: str | None = None
    page_start: int | None = None
    page_end: int | None = None


_DOC_COLUMNS = [
    "doc_id", "title", "family", "version", "effective_date", "approval", "status", "superseded_by",
    "visibility", "classification", "reference", "owner", "filename", "file_path", "content_hash",
    "num_pages", "num_chunks", "uploaded_by", "uploaded_at", "warnings",
]
_CHUNK_COLUMNS = ["chunk_id", "doc_id", "ord", "section", "section_title", "page_start", "page_end", "text",
                  "visibility"]


def _doc_from_row(row) -> DocumentRecord:
    data = dict(row)
    data["warnings"] = json.loads(data["warnings"])
    return DocumentRecord(**data)


def _chunk_from_row(row) -> ChunkRecord:
    return ChunkRecord(**dict(row))


def _placeholders(n: int) -> str:
    return ",".join("?" * n)


class Registry:
    def __init__(self, path: Path):
        self.path = path
        init_schema(path, SCHEMA)

    # --- meta / revision --------------------------------------------------------------------
    def get_meta(self, key: str) -> str | None:
        with read(self.path) as conn:
            row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None

    def set_meta(self, key: str, value: str) -> None:
        with transaction(self.path) as conn:
            conn.execute("INSERT INTO meta (key, value) VALUES (?, ?) "
                         "ON CONFLICT (key) DO UPDATE SET value = excluded.value", (key, value))

    def revision(self) -> int:
        """Bumped on every write; caches (such as the BM25 index) rebuild when it changes."""
        return int(self.get_meta("revision") or 0)

    @staticmethod
    def _bump(conn) -> None:
        conn.execute("INSERT INTO meta (key, value) VALUES ('revision', '1') "
                     "ON CONFLICT (key) DO UPDATE SET value = CAST(value AS INTEGER) + 1")

    # --- writes -----------------------------------------------------------------------------
    def add_document(self, doc: DocumentRecord, chunks: list[ChunkRecord]) -> None:
        doc.num_chunks = len(chunks)
        values = {**doc.__dict__, "warnings": json.dumps(doc.warnings)}
        with transaction(self.path) as conn:
            conn.execute(f"INSERT INTO documents ({','.join(_DOC_COLUMNS)}) VALUES ({_placeholders(len(_DOC_COLUMNS))})",
                         [values[c] for c in _DOC_COLUMNS])
            conn.executemany(
                f"INSERT INTO chunks ({','.join(_CHUNK_COLUMNS)}) VALUES ({_placeholders(len(_CHUNK_COLUMNS))})",
                [[getattr(ch, c) for c in _CHUNK_COLUMNS] for ch in chunks],
            )
            self._bump(conn)

    def set_statuses(self, updates: dict[str, tuple[str, str | None]]) -> None:
        """{doc_id: (status, superseded_by)} for every document in a family, in one transaction."""
        with transaction(self.path) as conn:
            conn.executemany("UPDATE documents SET status = ?, superseded_by = ? WHERE doc_id = ?",
                             [(status, by, doc_id) for doc_id, (status, by) in updates.items()])
            self._bump(conn)

    def delete_document(self, doc_id: str) -> None:
        with transaction(self.path) as conn:
            conn.execute("DELETE FROM documents WHERE doc_id = ?", (doc_id,))
            self._bump(conn)

    # --- document reads -----------------------------------------------------------------------
    def get_document(self, doc_id: str) -> DocumentRecord | None:
        with read(self.path) as conn:
            row = conn.execute("SELECT * FROM documents WHERE doc_id = ?", (doc_id,)).fetchone()
        return _doc_from_row(row) if row else None

    def get_documents(self, doc_ids: Iterable[str]) -> dict[str, DocumentRecord]:
        ids = list(dict.fromkeys(doc_ids))
        if not ids:
            return {}
        with read(self.path) as conn:
            rows = conn.execute(f"SELECT * FROM documents WHERE doc_id IN ({_placeholders(len(ids))})", ids).fetchall()
        return {r["doc_id"]: _doc_from_row(r) for r in rows}

    def find_by_hash(self, content_hash: str) -> DocumentRecord | None:
        with read(self.path) as conn:
            row = conn.execute("SELECT * FROM documents WHERE content_hash = ?", (content_hash,)).fetchone()
        return _doc_from_row(row) if row else None

    def find_by_filename(self, filename: str) -> list[DocumentRecord]:
        with read(self.path) as conn:
            rows = conn.execute("SELECT * FROM documents WHERE filename = ? ORDER BY uploaded_at", (filename,)).fetchall()
        return [_doc_from_row(r) for r in rows]

    def list_documents(self, levels: Iterable[str] | None = None) -> list[DocumentRecord]:
        """All documents, or only those whose visibility is in `levels`."""
        sql, args = "SELECT * FROM documents", []
        if levels is not None:
            levels = list(levels)
            if not levels:
                return []
            sql += f" WHERE visibility IN ({_placeholders(len(levels))})"
            args = levels
        with read(self.path) as conn:
            rows = conn.execute(sql + " ORDER BY family, uploaded_at", args).fetchall()
        return [_doc_from_row(r) for r in rows]

    def family_members(self, family: str) -> list[DocumentRecord]:
        with read(self.path) as conn:
            rows = conn.execute("SELECT * FROM documents WHERE family = ? ORDER BY uploaded_at", (family,)).fetchall()
        return [_doc_from_row(r) for r in rows]

    # --- chunk reads --------------------------------------------------------------------------
    def get_chunks(self, chunk_ids: Iterable[str]) -> dict[str, ChunkRecord]:
        ids = list(dict.fromkeys(chunk_ids))
        if not ids:
            return {}
        with read(self.path) as conn:
            rows = conn.execute(f"SELECT * FROM chunks WHERE chunk_id IN ({_placeholders(len(ids))})", ids).fetchall()
        return {r["chunk_id"]: _chunk_from_row(r) for r in rows}

    def chunks_for_doc(self, doc_id: str) -> list[ChunkRecord]:
        with read(self.path) as conn:
            rows = conn.execute("SELECT * FROM chunks WHERE doc_id = ? ORDER BY ord", (doc_id,)).fetchall()
        return [_chunk_from_row(r) for r in rows]

    def chunks_visible_to(self, levels: Iterable[str], doc_ids: Iterable[str] | None = None) -> list[ChunkRecord]:
        """Chunks a caller may search. The visibility filter is part of the SQL, so restricted text
        is never loaded for a caller without clearance."""
        levels = list(levels)
        if not levels:
            return []
        sql = f"SELECT * FROM chunks WHERE visibility IN ({_placeholders(len(levels))})"
        args: list = list(levels)
        if doc_ids is not None:
            ids = list(doc_ids)
            if not ids:
                return []
            sql += f" AND doc_id IN ({_placeholders(len(ids))})"
            args += ids
        with read(self.path) as conn:
            rows = conn.execute(sql + " ORDER BY doc_id, ord", args).fetchall()
        return [_chunk_from_row(r) for r in rows]
