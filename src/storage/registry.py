"""Document registry (SQLite): the source of truth for document metadata, version
lifecycle, visibility and chunk text.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Iterable, Iterator

from src.schemas.document import Chunk, DocumentMetadata

_SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    doc_id       TEXT PRIMARY KEY,
    family_id    TEXT NOT NULL,
    visibility   TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    meta_json    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_documents_family ON documents(family_id);
CREATE TABLE IF NOT EXISTS chunks (
    chunk_id   TEXT PRIMARY KEY,
    doc_id     TEXT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    ord        INTEGER NOT NULL,
    chunk_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chunks_doc ON chunks(doc_id);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


class Registry:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as conn:
            conn.executescript(_SCHEMA)

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=15)
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    # ------------------------------------------------------------------ meta
    def get_meta(self, key: str, default: str = "") -> str:
        with self._conn() as conn:
            row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else default

    def set_meta(self, key: str, value: str) -> None:
        with self._conn() as conn:
            conn.execute("INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                         (key, value))

    def bump_index_version(self) -> str:
        """Changes whenever the corpus changes; cached search structures key on it and audits record it."""
        version = uuid.uuid4().hex[:12]
        self.set_meta("index_version", version)
        return version

    @property
    def index_version(self) -> str:
        return self.get_meta("index_version", "empty")

    # ------------------------------------------------------------------ documents
    def upsert_document(self, doc: DocumentMetadata, chunks: Iterable[Chunk] | None = None) -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO documents(doc_id, family_id, visibility, content_hash, meta_json) VALUES(?,?,?,?,?) "
                "ON CONFLICT(doc_id) DO UPDATE SET family_id=excluded.family_id, visibility=excluded.visibility, "
                "content_hash=excluded.content_hash, meta_json=excluded.meta_json",
                (doc.doc_id, doc.family_id, doc.visibility, doc.content_hash, doc.model_dump_json()),
            )
            if chunks is not None:
                conn.execute("DELETE FROM chunks WHERE doc_id = ?", (doc.doc_id,))
                conn.executemany(
                    "INSERT INTO chunks(chunk_id, doc_id, ord, chunk_json) VALUES(?,?,?,?)",
                    [(c.chunk_id, c.doc_id, c.ord, c.model_dump_json()) for c in chunks],
                )

    def update_document(self, doc: DocumentMetadata) -> None:
        self.upsert_document(doc, chunks=None)

    def delete_document(self, doc_id: str) -> None:
        with self._conn() as conn:
            conn.execute("DELETE FROM chunks WHERE doc_id = ?", (doc_id,))
            conn.execute("DELETE FROM documents WHERE doc_id = ?", (doc_id,))

    def clear(self) -> None:
        with self._conn() as conn:
            conn.execute("DELETE FROM chunks")
            conn.execute("DELETE FROM documents")
            conn.execute("DELETE FROM meta")

    def get_document(self, doc_id: str) -> DocumentMetadata | None:
        with self._conn() as conn:
            row = conn.execute("SELECT meta_json FROM documents WHERE doc_id = ?", (doc_id,)).fetchone()
        return DocumentMetadata.model_validate_json(row[0]) if row else None

    def find_by_hash(self, content_hash: str) -> DocumentMetadata | None:
        with self._conn() as conn:
            row = conn.execute("SELECT meta_json FROM documents WHERE content_hash = ?", (content_hash,)).fetchone()
        return DocumentMetadata.model_validate_json(row[0]) if row else None

    def list_documents(self, visibilities: Iterable[str] | None = None) -> list[DocumentMetadata]:
        """All documents, or only those whose visibility label is in `visibilities`."""
        with self._conn() as conn:
            if visibilities is None:
                rows = conn.execute("SELECT meta_json FROM documents ORDER BY family_id, doc_id").fetchall()
            else:
                labels = list(visibilities)
                if not labels:
                    return []
                marks = ",".join("?" * len(labels))
                rows = conn.execute(
                    f"SELECT meta_json FROM documents WHERE visibility IN ({marks}) ORDER BY family_id, doc_id", labels
                ).fetchall()
        return [DocumentMetadata.model_validate_json(r[0]) for r in rows]

    def family(self, family_id: str) -> list[DocumentMetadata]:
        with self._conn() as conn:
            rows = conn.execute("SELECT meta_json FROM documents WHERE family_id = ? ORDER BY doc_id", (family_id,)).fetchall()
        return [DocumentMetadata.model_validate_json(r[0]) for r in rows]

    # ------------------------------------------------------------------ chunks
    def get_chunk(self, chunk_id: str) -> Chunk | None:
        with self._conn() as conn:
            row = conn.execute("SELECT chunk_json FROM chunks WHERE chunk_id = ?", (chunk_id,)).fetchone()
        return Chunk.model_validate_json(row[0]) if row else None

    def get_chunks(self, chunk_ids: Iterable[str]) -> dict[str, Chunk]:
        ids = list(chunk_ids)
        if not ids:
            return {}
        marks = ",".join("?" * len(ids))
        with self._conn() as conn:
            rows = conn.execute(f"SELECT chunk_json FROM chunks WHERE chunk_id IN ({marks})", ids).fetchall()
        chunks = [Chunk.model_validate_json(r[0]) for r in rows]
        return {c.chunk_id: c for c in chunks}

    def chunks_for_documents(self, doc_ids: Iterable[str]) -> list[Chunk]:
        ids = list(doc_ids)
        if not ids:
            return []
        marks = ",".join("?" * len(ids))
        with self._conn() as conn:
            rows = conn.execute(
                f"SELECT chunk_json FROM chunks WHERE doc_id IN ({marks}) ORDER BY doc_id, ord", ids
            ).fetchall()
        return [Chunk.model_validate_json(r[0]) for r in rows]

    def counts(self) -> dict[str, int]:
        with self._conn() as conn:
            docs = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
            chunks = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        return {"documents": docs, "chunks": chunks}
