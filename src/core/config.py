"""Application settings, loaded from environment variables (and .env if present)."""
from __future__ import annotations

import os
from dataclasses import dataclass, fields, replace
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]

DEFAULT_API_KEYS = (
    "emp-demo-key:employee1:employee,"
    "aud-demo-key:auditor1:auditor,"
    "rev-demo-key:reviewer1:reviewer,"
    "adm-demo-key:admin1:policy_admin"
)

# The two configurations compared in the evaluation report (FR-09).
CONFIG_PRESETS: dict[str, dict] = {
    "A": {"chunking": "fixed", "hybrid": False, "reranker": False},
    "B": {"chunking": "section", "hybrid": True, "reranker": True},
}


@dataclass(frozen=True)
class Settings:
    config_name: str = "B"
    data_dir: Path = ROOT / "data"

    # Ingestion / chunking (FR-01, FR-02)
    chunking: str = "section"          # section | fixed
    section_max_words: int = 180       # all-MiniLM-L6-v2 truncates at 256 word pieces
    fixed_chunk_tokens: int = 500      # tokens approximated as whitespace words
    fixed_chunk_overlap: int = 50
    max_upload_mb: int = 20

    # Embeddings + vector index
    embedding_backend: str = "sentence-transformers"   # sentence-transformers | hash (tests)
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    vector_backend: str = "chroma"                     # chroma | memory (tests)

    # Retrieval (FR-02)
    hybrid: bool = True
    reranker: bool = True
    reranker_model: str = "cross-encoder/ms-marco-MiniLM-L-6-v2"
    candidates_per_retriever: int = 20
    rerank_pool: int = 15
    top_k: int = 5
    rrf_k: int = 60

    # Evidence thresholds (FR-06). Tuned on the synthetic corpus in Step 6/8.
    min_rerank_score: float = -2.0
    strong_rerank_score: float = 3.0
    min_vector_score: float = 0.30
    strong_vector_score: float = 0.55
    min_coverage: float = 0.6

    # LLM (FR-03, FR-05)
    llm_provider: str = "ollama"       # ollama | extractive
    ollama_url: str = "http://localhost:11434"
    ollama_model: str = "qwen2.5:7b-instruct"
    llm_timeout_s: float = 120.0
    compose_k: int = 4
    max_compose_attempts: int = 2

    # Auth (FR-07)
    api_keys: str = DEFAULT_API_KEYS

    # --- derived paths -------------------------------------------------------------------
    @property
    def index_dir(self) -> Path:
        return self.data_dir / "index"

    @property
    def sqlite_path(self) -> Path:
        return self.index_dir / "policyqa.sqlite"

    @property
    def chroma_dir(self) -> Path:
        return self.index_dir / "chroma"

    @property
    def files_dir(self) -> Path:
        return self.index_dir / "files"

    @property
    def policies_dir(self) -> Path:
        return self.data_dir / "policies"

    def with_overrides(self, **overrides) -> "Settings":
        return replace(self, **overrides)

    def with_preset(self, name: str) -> "Settings":
        if name not in CONFIG_PRESETS:
            raise ValueError(f"Unknown config preset {name!r}; expected one of {sorted(CONFIG_PRESETS)}")
        return replace(self, config_name=name, **CONFIG_PRESETS[name])

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv(ROOT / ".env", override=False)
        settings = cls().with_preset(os.getenv("POLICYQA_CONFIG", "B"))

        overrides: dict = {}
        for f in fields(cls):
            raw = os.getenv(f"POLICYQA_{f.name.upper()}")
            if raw is None or f.name == "config_name":
                continue
            current = getattr(settings, f.name)
            if isinstance(current, bool):
                overrides[f.name] = raw.strip().lower() in {"1", "true", "yes", "on"}
            elif isinstance(current, int):
                overrides[f.name] = int(raw)
            elif isinstance(current, float):
                overrides[f.name] = float(raw)
            elif isinstance(current, Path):
                path = Path(raw)
                overrides[f.name] = path if path.is_absolute() else ROOT / path
            else:
                overrides[f.name] = raw
        return replace(settings, **overrides)
