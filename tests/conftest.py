"""Shared fixtures.

The suite is self-contained and offline: it generates the synthetic corpus into a
temporary directory, indexes it with the deterministic hashing embedder and uses the
extractive composer (or a fake LLM where a test needs one). No network, no Ollama, no
model download.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import seed_policies  # noqa: E402
from src.core.auth import User  # noqa: E402
from src.core.config import load_settings  # noqa: E402
from src.pipeline.graph import PolicyAssistant  # noqa: E402

T1 = "travel-expense-policy-v1.0"
T2 = "travel-expense-policy-v2.0"
T3 = "travel-expense-policy-v3.0"
HR_DOC = "hr-disciplinary-investigation-procedure-v1.0"
AUDIT_DOC = "internal-audit-investigation-policy-v1.1"


@pytest.fixture(scope="session")
def policy_dir(tmp_path_factory) -> Path:
    directory = tmp_path_factory.mktemp("policies")
    seed_policies.main(directory)
    return directory


@pytest.fixture(scope="session")
def settings(policy_dir, tmp_path_factory):
    return load_settings(policy_dir=policy_dir, index_dir=tmp_path_factory.mktemp("index"),
                         embedding_provider="hashing", llm_provider="none")


@pytest.fixture(scope="session")
def assistant(settings) -> PolicyAssistant:
    instance = PolicyAssistant(settings)
    instance.indexer.ingest_directory()
    return instance


@pytest.fixture(scope="session")
def users() -> dict[str, User]:
    return {role: User(user_id=f"test-{role}", role=role) for role in ("employee", "auditor", "hr_admin", "policy_admin")}


class FakeLLM:
    """Returns a canned reply and records the prompt it was given."""

    name = "fake-llm"

    def __init__(self, reply: str):
        self.reply = reply
        self.prompts: list[str] = []

    def generate(self, system: str, prompt: str, json_mode: bool = True) -> str:
        self.prompts.append(prompt)
        return self.reply


@pytest.fixture()
def with_llm(assistant, settings):
    """Factory: an assistant on the same index whose composer is a FakeLLM with the given reply."""

    def factory(reply: str) -> tuple[PolicyAssistant, FakeLLM]:
        fake = FakeLLM(reply)
        return PolicyAssistant(settings, embedder=assistant.embedder, llm=fake), fake

    return factory
