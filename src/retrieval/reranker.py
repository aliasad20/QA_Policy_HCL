"""Cross-encoder reranker. Unlike the embedder, it reads the question and a passage together, so it
can tell "claims must be submitted within 15 days" (answers the question) from a checklist line
that merely mentions claims. Its score is what the evidence threshold is applied to."""
from __future__ import annotations

import threading
from collections.abc import Sequence

from src.core.config import Settings


class CrossEncoderReranker:
    def __init__(self, model_name: str):
        self.name = model_name
        self._model = None
        self._lock = threading.Lock()

    def _load(self):
        if self._model is None:
            with self._lock:
                if self._model is None:
                    import torch
                    from sentence_transformers import CrossEncoder

                    # Raw logits (no sigmoid) keep relevant and irrelevant passages far apart.
                    self._model = CrossEncoder(self.name, activation_fn=torch.nn.Identity())
        return self._model

    def score(self, query: str, texts: Sequence[str]) -> list[float]:
        if not texts:
            return []
        scores = self._load().predict([(query, t) for t in texts], show_progress_bar=False,
                                      convert_to_numpy=True)
        return [float(s) for s in scores]


_CACHE: dict[str, CrossEncoderReranker] = {}


def build_reranker(settings: Settings) -> CrossEncoderReranker | None:
    if not settings.reranker:
        return None
    if settings.reranker_model not in _CACHE:
        _CACHE[settings.reranker_model] = CrossEncoderReranker(settings.reranker_model)
    return _CACHE[settings.reranker_model]
