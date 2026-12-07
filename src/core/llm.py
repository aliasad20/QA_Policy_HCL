"""Local LLM client (Ollama).

The assistant works without any LLM: when Ollama is not reachable the pipeline uses the
extractive composer, which answers with verbatim policy sentences. Policy text is only
ever sent to the configured local endpoint.
"""
from __future__ import annotations

import logging
from typing import Protocol

import requests

from src.core.config import Settings

log = logging.getLogger(__name__)


class LLMClient(Protocol):
    name: str

    def generate(self, system: str, prompt: str, json_mode: bool = True) -> str: ...


class OllamaClient:
    def __init__(self, base_url: str, model: str, timeout_s: int = 120):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout_s = timeout_s
        self.name = f"ollama:{model}"

    def is_available(self) -> bool:
        """True when the Ollama server answers and the configured model has been pulled."""
        try:
            response = requests.get(f"{self.base_url}/api/tags", timeout=2)
            response.raise_for_status()
            names = {m.get("name", "") for m in response.json().get("models", [])}
        except Exception:
            return False
        return self.model in names or f"{self.model}:latest" in names

    def generate(self, system: str, prompt: str, json_mode: bool = True) -> str:
        payload = {
            "model": self.model,
            "stream": False,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
            # temperature 0 and a fixed seed keep answers reproducible for reviewers
            "options": {"temperature": 0, "seed": 42, "num_ctx": 8192},
        }
        if json_mode:
            payload["format"] = "json"
        response = requests.post(f"{self.base_url}/api/chat", json=payload, timeout=self.timeout_s)
        response.raise_for_status()
        return response.json().get("message", {}).get("content", "")


def get_llm(settings: Settings) -> LLMClient | None:
    """Return a ready LLM client, or None when the extractive composer should be used."""
    provider = settings.llm_provider.lower()
    if provider in ("none", "extractive", "off"):
        return None
    client = OllamaClient(settings.ollama_base_url, settings.ollama_model, settings.llm_timeout_s)
    if client.is_available():
        return client
    if provider == "ollama":
        raise RuntimeError(
            f"LLM_PROVIDER=ollama but model '{settings.ollama_model}' is not available at "
            f"{settings.ollama_base_url}. Start Ollama and run: ollama pull {settings.ollama_model}"
        )
    log.warning("Ollama model %s not reachable at %s; using the extractive composer.",
                settings.ollama_model, settings.ollama_base_url)
    return None
