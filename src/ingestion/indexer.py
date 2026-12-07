"""Ingestion orchestrator: load -> metadata -> chunk -> embed -> store -> link versions."""
from __future__ import annotations

import json
import logging
from pathlib import Path

from src.core.config import Settings
from src.ingestion.chunker import chunk_document, embedding_text
from src.ingestion.embedder import Embedder
from src.ingestion.loader import SUPPORTED_EXTENSIONS, load_document
from src.ingestion.metadata import extract_metadata
from src.ingestion.versioning import relink_versions
from src.schemas.document import IngestResult
from src.storage.registry import Registry
from src.storage.vector_store import VectorStore

log = logging.getLogger(__name__)
MANIFEST_NAME = "manifest.json"


class EmbedderMismatch(RuntimeError):
    pass


class Indexer:
    def __init__(self, settings: Settings, registry: Registry, store: VectorStore, embedder: Embedder):
        self.settings = settings
        self.registry = registry
        self.store = store
        self.embedder = embedder

    def check_embedder(self) -> None:
        """The index and the queries must use the same embedding model."""
        built_with = self.registry.get_meta("embedder")
        if built_with and built_with != self.embedder.name:
            raise EmbedderMismatch(
                f"The index was built with embedder '{built_with}' but '{self.embedder.name}' is loaded. "
                "Rebuild it with: python scripts/ingest_policies.py --rebuild"
            )

    def reset(self) -> None:
        self.store.clear()
        self.registry.clear()

    def ingest_file(self, path: str | Path, admin_metadata: dict | None = None, ingested_by: str = "system",
                    relink: bool = True) -> IngestResult:
        self.check_embedder()
        loaded = load_document(path)

        duplicate = self.registry.find_by_hash(loaded.content_hash)
        if duplicate is not None:
            return IngestResult(doc_id=duplicate.doc_id, title=duplicate.title, version=duplicate.version,
                                status=duplicate.status, lifecycle=duplicate.lifecycle, visibility=duplicate.visibility,
                                n_chunks=duplicate.n_chunks, skipped=True,
                                warnings=["Identical file already indexed; skipped"])

        meta = extract_metadata(loaded, admin_metadata, ingested_by=ingested_by)
        existing = self.registry.get_document(meta.doc_id)
        if existing is not None:
            # Same family and version but different content: replace, and say so.
            meta.warnings.append(f"Replaced previously indexed content for {meta.doc_id} (file content changed)")
            self.store.delete_document(meta.doc_id)

        chunks = chunk_document(loaded, meta.doc_id, self.settings.chunk_max_words, self.settings.chunk_overlap_words)
        meta.n_chunks = len(chunks)
        vectors = self.embedder.embed([embedding_text(meta.title, meta.version, c) for c in chunks])
        self.store.add([c.chunk_id for c in chunks], vectors, doc_id=meta.doc_id, visibility=meta.visibility)
        self.registry.upsert_document(meta, chunks)
        self.registry.set_meta("embedder", self.embedder.name)
        if relink:
            relink_versions(self.registry)
            self.registry.bump_index_version()
        stored = self.registry.get_document(meta.doc_id) or meta
        # Log identifiers only, never passage text.
        log.info("Indexed %s (%d chunks, visibility=%s, lifecycle=%s)", stored.doc_id, stored.n_chunks,
                 stored.visibility, stored.lifecycle)
        return IngestResult(doc_id=stored.doc_id, title=stored.title, version=stored.version, status=stored.status,
                            lifecycle=stored.lifecycle, visibility=stored.visibility, n_chunks=stored.n_chunks,
                            warnings=stored.warnings)

    def ingest_directory(self, directory: str | Path | None = None) -> list[IngestResult]:
        """Index every supported file under `directory`, using manifest.json for governance metadata."""
        directory = Path(directory or self.settings.policy_dir)
        manifest = load_manifest(directory)
        results: list[IngestResult] = []
        files = sorted(p for p in directory.rglob("*") if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS
                       and p.name.lower() not in ("readme.md", "sources.md", "notice.md"))
        for path in files:
            relative = path.relative_to(directory).as_posix()
            results.append(self.ingest_file(path, manifest.get(relative), ingested_by="seed", relink=False))
        relink_versions(self.registry)
        self.registry.bump_index_version()
        final = []
        for result in results:
            stored = self.registry.get_document(result.doc_id)
            if stored is not None and not result.skipped:
                result = result.model_copy(update={"lifecycle": stored.lifecycle, "warnings": stored.warnings})
            final.append(result)
        return final


def load_manifest(directory: Path) -> dict[str, dict]:
    """manifest.json maps a relative file path to the governance metadata an admin would enter at upload."""
    path = Path(directory) / MANIFEST_NAME
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return {entry["file"]: {k: v for k, v in entry.items() if k != "file"} for entry in data.get("documents", [])}
