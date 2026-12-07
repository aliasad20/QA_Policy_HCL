"""Smoke test for Step 3: is the local LLM reachable, and do embeddings behave sensibly?

    python scripts/check_models.py
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np  # noqa: E402

from src.core.config import Settings  # noqa: E402
from src.core.llm import LLMError, build_llm  # noqa: E402
from src.ingestion.embedder import build_embedder  # noqa: E402

PASSAGE = "Travel Policy v2, section 4: Claims must be submitted within 15 days of trip completion."


def check_llm(settings: Settings) -> bool:
    llm = build_llm(settings)
    if llm is None:
        print("LLM: provider is 'extractive' (no LLM) - skipped")
        return True
    ok, detail = llm.health()
    print(f"LLM health: {detail}")
    if not ok:
        return False
    system = (
        "Answer only from the passage. Respond as JSON: "
        '{"answerable": true|false, "answer": "...", "missing": "..."}'
    )
    for question in ("When must travel expense claims be submitted?", "Are exceptions automatically approved?"):
        start = time.perf_counter()
        try:
            out = llm.generate_json(system, f"Passage [1]: {PASSAGE}\n\nQuestion: {question}")
        except LLMError as exc:
            print(f"LLM call failed: {exc}")
            return False
        print(f"  {question}\n    -> {out}  ({time.perf_counter() - start:.1f}s)")
    return True


def check_embeddings(settings: Settings) -> bool:
    embedder = build_embedder(settings)
    start = time.perf_counter()
    texts = [
        "When must travel expense claims be submitted?",
        "Claims must be submitted within 15 days of trip completion.",
        "How long do I have to file a reimbursement after my business trip?",
        "Passwords must be at least 12 characters long.",
    ]
    vecs = embedder.embed(texts)
    print(f"\nEmbeddings: {embedder.name}, shape {vecs.shape}, loaded+encoded in {time.perf_counter() - start:.1f}s")
    print(f"  unit length: {np.allclose(np.linalg.norm(vecs, axis=1), 1.0, atol=1e-4)}")
    for i in (1, 2, 3):
        print(f"  cos(question, {texts[i][:45]!r}) = {float(vecs[0] @ vecs[i]):.3f}")
    related = min(float(vecs[0] @ vecs[1]), float(vecs[0] @ vecs[2]))
    return vecs.shape[1] == 384 and related > float(vecs[0] @ vecs[3])


if __name__ == "__main__":
    s = Settings.from_env()
    llm_ok = check_llm(s)
    emb_ok = check_embeddings(s)
    print(f"\nLLM ok: {llm_ok}   embeddings ok: {emb_ok}")
    sys.exit(0 if llm_ok and emb_ok else 1)
