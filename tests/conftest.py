"""Shared fixtures. Tests run offline: hash embeddings, in-memory vectors, no LLM."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from src.core.config import Settings

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))


def offline_settings(data_dir: Path, **overrides) -> Settings:
    base = Settings(data_dir=data_dir, embedding_backend="hash", vector_backend="memory", reranker=False,
                    llm_provider="extractive")
    return base.with_overrides(**overrides)


@pytest.fixture(scope="session")
def corpus_dir(tmp_path_factory) -> Path:
    """The synthetic corpus, generated fresh so tests never depend on data/policies."""
    import seed_policies

    out = tmp_path_factory.mktemp("policies")
    seed_policies.generate(out)
    return out


@pytest.fixture(scope="session")
def manifest(corpus_dir) -> list[dict]:
    return json.loads((corpus_dir / "manifest.json").read_text(encoding="utf-8"))
