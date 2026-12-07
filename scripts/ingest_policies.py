"""Index every policy file under data/policies (FR-01, FR-02).

Run:  python scripts/ingest_policies.py            # add new / changed files
      python scripts/ingest_policies.py --rebuild  # drop the index and rebuild it (needed after changing the embedder)
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.core.config import get_settings  # noqa: E402
from src.ingestion.embedder import get_embedder  # noqa: E402
from src.ingestion.indexer import EmbedderMismatch, Indexer  # noqa: E402
from src.storage.registry import Registry  # noqa: E402
from src.storage.vector_store import VectorStore  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rebuild", action="store_true", help="drop the existing index first")
    parser.add_argument("--dir", type=Path, default=None, help="policy directory (default: data/policies)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")

    settings = get_settings()
    indexer = Indexer(settings, Registry(settings.registry_path), VectorStore(settings.chroma_dir), get_embedder(settings))
    if args.rebuild:
        indexer.reset()
    try:
        results = indexer.ingest_directory(args.dir)
    except EmbedderMismatch as exc:
        print(f"Cannot add to the existing index: {exc}", file=sys.stderr)
        return 1
    print(f"Embedder: {indexer.embedder.name}")
    print(f"{'document':58} {'ver':8} {'status':10} {'lifecycle':18} {'visibility':24} chunks")
    for r in results:
        flag = " (unchanged)" if r.skipped else ""
        print(f"{r.doc_id[:58]:58} {r.version:8} {r.status:10} {r.lifecycle:18} {r.visibility:24} {r.n_chunks}{flag}")
    warnings = [(r.doc_id, w) for r in results for w in r.warnings if not r.skipped]
    if warnings:
        print("\nFlags raised during ingestion (nothing was guessed):")
        for doc_id, warning in warnings:
            print(f"  - {doc_id}: {warning}")
    counts = indexer.registry.counts()
    print(f"\nIndexed {counts['documents']} documents, {counts['chunks']} chunks. Index version {indexer.registry.index_version}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
