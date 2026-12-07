"""Defence in depth for FR-07. The visibility filter is already part of every search query; this
second check runs on the assembled passages, so a bug in one store can never put restricted
text in front of the LLM."""
from __future__ import annotations

import logging
from collections.abc import Iterable

log = logging.getLogger(__name__)


def enforce_visibility(items: list, levels: Iterable[str], visibility_of=lambda item: item.visibility) -> list:
    allowed = set(levels)
    kept = [item for item in items if visibility_of(item) in allowed]
    if len(kept) != len(items):
        # Log counts only: never the text or ids of what was blocked.
        log.error("Access filter removed %d passage(s) that a search returned outside the caller's levels",
                  len(items) - len(kept))
    return kept
