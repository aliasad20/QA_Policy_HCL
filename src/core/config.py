"""Central configuration.

Every tunable lives here and can be overridden with an environment variable or a
`.env` file in the project root. Nothing in this file is a hackathon rule: these are
our engineering choices, and the retrieval / evidence thresholds are starting values
that were tuned with `evaluation/runner.py`.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]

# Demo credentials only. Format: "<api key>:<user id>:<role>" separated by commas.
# Real deployments would replace this with SSO / OIDC (see docs/security_assumptions.md).
DEFAULT_API_KEYS = (
    "demo-employee-key:emp001:employee,"
    "demo-auditor-key:aud001:auditor,"
    "demo-hr-key:hr001:hr_admin,"
    "demo-admin-key:adm001:policy_admin"
)


def _load_dotenv(path: Path) -> None:
    """Minimal .env reader (KEY=VALUE per line); existing environment variables win."""
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


@dataclass(frozen=True)
class Settings:
    base_dir: Path
    policy_dir: Path
    index_dir: Path

    # Embeddings: auto = sentence-transformers if it can be loaded, else the offline hashing embedder.
    embedding_provider: str = "auto"
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"

    # Answer composer: auto = local Ollama model if reachable, else the extractive composer.
    llm_provider: str = "auto"
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "qwen2.5:7b-instruct"
    llm_timeout_s: int = 120

    # Chunking (FR-02). Sizes are in words; 260 words is roughly 350 tokens.
    chunk_max_words: int = 260
    chunk_overlap_words: int = 40

    # Retrieval (FR-02)
    top_k_vector: int = 10
    top_k_keyword: int = 10
    rrf_k: int = 60
    top_k_final: int = 5

    # Evidence sufficiency and grounding (FR-03, FR-06)
    min_sentence_support: float = 0.60   # query-term coverage a single sentence needs to be answer evidence
    min_chunk_support: float = 0.50      # coverage a passage needs before an LLM is allowed to compose from it
    min_semantic_similarity: float = 0.45  # cosine floor used only with a real semantic embedder
    min_claim_support: float = 0.60      # share of a generated claim's terms that must appear in its cited passage
    # A clause is answer evidence only if it (or its heading) covers every specific term of the question.
    strict_term_coverage: bool = True

    api_keys: str = DEFAULT_API_KEYS

    @property
    def registry_path(self) -> Path:
        return self.index_dir / "registry.sqlite"

    @property
    def audit_path(self) -> Path:
        return self.index_dir / "audit.sqlite"

    @property
    def chroma_dir(self) -> Path:
        return self.index_dir / "chroma"

    def with_overrides(self, **kwargs) -> "Settings":
        return replace(self, **kwargs)


def load_settings(**overrides) -> Settings:
    _load_dotenv(BASE_DIR / ".env")
    env = os.environ
    data_dir = Path(env.get("POLICY_DATA_DIR", BASE_DIR / "data"))

    def _f(name: str, default: float) -> float:
        return float(env.get(name, default))

    def _i(name: str, default: int) -> int:
        return int(env.get(name, default))

    settings = Settings(
        base_dir=BASE_DIR,
        policy_dir=Path(env.get("POLICY_DIR", data_dir / "policies")),
        index_dir=Path(env.get("POLICY_INDEX_DIR", data_dir / "index")),
        embedding_provider=env.get("EMBEDDING_PROVIDER", "auto"),
        embedding_model=env.get("EMBEDDING_MODEL", "sentence-transformers/all-MiniLM-L6-v2"),
        llm_provider=env.get("LLM_PROVIDER", "auto"),
        ollama_base_url=env.get("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/"),
        ollama_model=env.get("OLLAMA_MODEL", "qwen2.5:7b-instruct"),
        llm_timeout_s=_i("LLM_TIMEOUT_S", 120),
        chunk_max_words=_i("CHUNK_MAX_WORDS", 260),
        chunk_overlap_words=_i("CHUNK_OVERLAP_WORDS", 40),
        top_k_vector=_i("TOP_K_VECTOR", 10),
        top_k_keyword=_i("TOP_K_KEYWORD", 10),
        rrf_k=_i("RRF_K", 60),
        top_k_final=_i("TOP_K_FINAL", 5),
        min_sentence_support=_f("MIN_SENTENCE_SUPPORT", 0.60),
        min_chunk_support=_f("MIN_CHUNK_SUPPORT", 0.50),
        min_semantic_similarity=_f("MIN_SEMANTIC_SIMILARITY", 0.45),
        min_claim_support=_f("MIN_CLAIM_SUPPORT", 0.60),
        strict_term_coverage=env.get("STRICT_TERM_COVERAGE", "true").lower() in ("1", "true", "yes"),
        api_keys=env.get("POLICY_API_KEYS", DEFAULT_API_KEYS),
    )
    return settings.with_overrides(**overrides) if overrides else settings


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return load_settings()
