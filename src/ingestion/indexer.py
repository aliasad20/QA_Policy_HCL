"""Ingestion service: upload -> extract -> metadata -> link versions -> chunk -> embed -> index.

Mirrors the ingestion block diagram. Either everything is stored or nothing is: a failure after the
registry write removes the document again.
"""
from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field
from pathlib import Path

from src.core.config import Settings
from src.ingestion.chunker import ChunkDraft, chunk_by_section, chunk_fixed, contextualize
from src.ingestion.embedder import Embedder
from src.ingestion.loader import IngestionError, LoadedDocument, load_document
from src.ingestion.metadata import VISIBILITY_LEVELS, check_visibility, extract_metadata
from src.ingestion.versioning import relink_family
from src.storage.db import utc_now
from src.storage.registry import ChunkRecord, DocumentRecord, Registry
from src.storage.vector_store import VectorStore

log = logging.getLogger(__name__)


@dataclass
class IngestResult:
    document: DocumentRecord
    duplicate: bool
    chunks: int
    warnings: list[str] = field(default_factory=list)
    version_changes: list[str] = field(default_factory=list)


class IngestionService:
    def __init__(self, settings: Settings, registry: Registry, vector_store: VectorStore, embedder: Embedder):
        self.settings = settings
        self.registry = registry
        self.vector_store = vector_store
        self.embedder = embedder
        settings.files_dir.mkdir(parents=True, exist_ok=True)

    # The same embedding model and chunking must be used for every chunk and every query;
    # mixing them silently would make similarity scores meaningless.
    @property
    def index_signature(self) -> str:
        s = self.settings
        chunking = (f"section:{s.section_max_words}" if s.chunking == "section"
                    else f"fixed:{s.fixed_chunk_tokens}/{s.fixed_chunk_overlap}")
        return f"{self.embedder.name}|{chunking}"

    def check_index_signature(self) -> None:
        stored = self.registry.get_meta("index_signature")
        if stored is not None and stored != self.index_signature:
            raise RuntimeError(f"The index was built with '{stored}' but the current settings are "
                               f"'{self.index_signature}'. Delete {self.settings.index_dir} and re-ingest, "
                               "or restore the original settings.")

    def chunk(self, doc: LoadedDocument) -> list[ChunkDraft]:
        if self.settings.chunking == "fixed":
            return chunk_fixed(doc.pages, self.settings.fixed_chunk_tokens, self.settings.fixed_chunk_overlap)
        return chunk_by_section(doc.pages, self.settings.section_max_words)

    def ingest(self, data: bytes, filename: str, visibility: str, uploaded_by: str, owner: str = "",
               overrides: dict | None = None) -> IngestResult:
        filename = Path(filename).name[:200]                 # never trust a client-supplied path
        if visibility not in VISIBILITY_LEVELS:
            raise IngestionError(f"Visibility must be one of {', '.join(VISIBILITY_LEVELS)}.")
        self.check_index_signature()

        content_hash = hashlib.sha256(data).hexdigest()
        existing = self.registry.find_by_hash(content_hash)
        if existing:
            return IngestResult(existing, duplicate=True, chunks=existing.num_chunks,
                                warnings=["Identical file already ingested; nothing was changed."])

        loaded = load_document(data, filename, self.settings.max_upload_mb * 1024 * 1024)
        meta, warnings = extract_metadata(loaded, overrides)
        check_visibility(visibility, meta.classification)

        drafts = self.chunk(loaded)
        if not drafts:
            raise IngestionError("No text could be split into passages.")

        doc_id = f"doc_{content_hash[:12]}"
        path = self.settings.files_dir / f"{doc_id}{Path(filename).suffix.lower()}"
        path.write_bytes(data)                               # original kept for citations and replay

        doc = DocumentRecord(
            doc_id=doc_id, title=meta.title, family=meta.family, version=meta.version,
            effective_date=meta.effective_date, approval=meta.approval, status="unknown",
            visibility=visibility, classification=meta.classification, reference=meta.reference,
            owner=owner.strip() or "unknown", filename=filename, file_path=str(path), content_hash=content_hash,
            uploaded_by=uploaded_by, uploaded_at=utc_now(), num_pages=loaded.num_pages, warnings=warnings,
        )
        chunks = [ChunkRecord(chunk_id=f"{doc_id}#{i:03d}", doc_id=doc_id, ord=i, text=d.text,
                              visibility=visibility, section=d.section, section_title=d.section_title,
                              page_start=d.page_start, page_end=d.page_end) for i, d in enumerate(drafts)]
        vectors = self.embedder.embed([contextualize(meta.title, d.section_title, d.text) for d in drafts])

        self.registry.add_document(doc, chunks)
        try:
            self.vector_store.add([c.chunk_id for c in chunks], vectors, doc_id=doc_id, visibility=visibility)
            if self.registry.get_meta("index_signature") is None:
                self.registry.set_meta("index_signature", self.index_signature)
            changes = relink_family(self.registry, meta.family, new_doc_id=doc_id)
        except Exception:
            log.exception("Indexing failed for %s; rolling back", doc_id)
            self.vector_store.delete_doc(doc_id)
            self.registry.delete_document(doc_id)
            path.unlink(missing_ok=True)
            raise

        stored = self.registry.get_document(doc_id)
        log.info("Ingested %s as %s (%d chunks, status %s)", filename, doc_id, len(chunks), stored.status)
        return IngestResult(stored, duplicate=False, chunks=len(chunks), warnings=warnings, version_changes=changes)
