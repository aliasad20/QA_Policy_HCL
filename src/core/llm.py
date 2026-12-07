"""LLM client. The LLM only writes text; every decision about access, versions and grounding
is made by deterministic code around it.

Providers:
  ollama      local model through the Ollama REST API (policy text never leaves the machine)
  extractive  no LLM: callers fall back to quoting the best supporting sentence
"""
from __future__ import annotations

import json
import threading

import httpx

from src.core.config import Settings


class LLMError(RuntimeError):
    """The LLM was unreachable or returned something unusable. Callers fall back, never guess."""


class OllamaLLM:
    def __init__(self, url: str, model: str, timeout_s: float = 120.0):
        self.url = url.rstrip("/")
        self.model = model
        self.name = f"ollama:{model}"
        self._client = httpx.Client(timeout=timeout_s)
        self._lock = threading.Lock()  # one generation at a time on a single local GPU

    def generate_json(self, system: str, user: str) -> dict:
        """Chat completion constrained to a JSON object. Deterministic settings for reproducibility."""
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "stream": False,
            "format": "json",
            "keep_alive": "30m",
            "options": {"temperature": 0, "seed": 7, "num_ctx": 4096},
        }
        try:
            with self._lock:
                resp = self._client.post(f"{self.url}/api/chat", json=payload)
        except httpx.HTTPError as exc:
            raise LLMError(f"Ollama unreachable at {self.url}: {exc.__class__.__name__}") from exc
        if resp.status_code != 200:
            raise LLMError(f"Ollama returned HTTP {resp.status_code}: {resp.text[:200]}")

        content = resp.json().get("message", {}).get("content", "")
        try:
            data = json.loads(content)
        except json.JSONDecodeError as exc:
            raise LLMError("LLM output was not valid JSON") from exc
        if not isinstance(data, dict):
            raise LLMError("LLM output was JSON but not an object")
        return data

    def health(self) -> tuple[bool, str]:
        """Is the server up and the model pulled?"""
        try:
            resp = self._client.get(f"{self.url}/api/tags", timeout=5)
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            return False, f"Ollama unreachable at {self.url} ({exc.__class__.__name__})"
        names = {m.get("name") for m in resp.json().get("models", [])}
        if self.model not in names:
            return False, f"Model {self.model!r} not pulled; run: ollama pull {self.model}"
        return True, f"{self.model} available"


def build_llm(settings: Settings) -> OllamaLLM | None:
    if settings.llm_provider == "extractive":
        return None
    if settings.llm_provider == "ollama":
        return OllamaLLM(settings.ollama_url, settings.ollama_model, settings.llm_timeout_s)
    raise ValueError(f"Unknown llm_provider {settings.llm_provider!r}; expected 'ollama' or 'extractive'")
