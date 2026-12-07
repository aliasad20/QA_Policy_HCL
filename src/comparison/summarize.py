"""Summarise supported differences.

The list of differences is produced deterministically and each one carries the exact
text and a citation for both sides. The summary sentence is a template by default. If a
local LLM is available it may rewrite the summary, but the rewrite is accepted only when
every number in it also appears in the cited clauses; otherwise the template is kept.
"""
from __future__ import annotations

import logging

from src.comparison.diff import RawDifference
from src.core.llm import LLMClient
from src.core.text import numeric_tokens

log = logging.getLogger(__name__)

_SYSTEM = ("You summarise differences between two policy documents. Use only the differences provided. "
           "Do not add facts, numbers or interpretation. Write at most 90 words of plain prose. "
           "Refer to the documents as A and B.")


def describe(difference: RawDifference, a_ref: str | None, b_ref: str | None) -> str:
    topic = difference.topic or "Clause"
    if difference.kind == "changed":
        change = "; ".join(difference.quantity_changes) if difference.quantity_changes else "wording differs, no differing amount or time limit detected"
        return f"{topic}: {change}. A: \"{difference.a.text}\" [{a_ref}] B: \"{difference.b.text}\" [{b_ref}]"
    if difference.kind == "only_in_a":
        return f"{topic}: only in A. \"{difference.a.text}\" [{a_ref}]"
    if difference.kind == "only_in_b":
        return f"{topic}: only in B. \"{difference.b.text}\" [{b_ref}]"
    return f"{topic}: same in both. \"{difference.a.text}\" [{a_ref}] [{b_ref}]"


def template_summary(label_a: str, label_b: str, topic: str, lines: list[str], counts: dict[str, int]) -> str:
    scope = f" on \"{topic}\"" if topic else ""
    head = (f"Comparison of A = {label_a} and B = {label_b}{scope}: {counts.get('changed', 0)} changed, "
            f"{counts.get('only_in_a', 0)} only in A, {counts.get('only_in_b', 0)} only in B, "
            f"{counts.get('unchanged', 0)} the same.")
    return head + ("\n" + "\n".join(f"- {line}" for line in lines) if lines else "")


def llm_summary(llm: LLMClient | None, label_a: str, label_b: str, lines: list[str]) -> str | None:
    if llm is None or not lines:
        return None
    prompt = f"A = {label_a}\nB = {label_b}\n\nDIFFERENCES\n" + "\n".join(f"- {line}" for line in lines)
    try:
        text = llm.generate(_SYSTEM, prompt, json_mode=False).strip()
    except Exception as exc:
        log.warning("LLM summary failed (%s); keeping the template summary", type(exc).__name__)
        return None
    allowed = numeric_tokens("\n".join(lines) + f" {label_a} {label_b}")
    if not text or len(text.split()) > 140 or not numeric_tokens(text) <= allowed:
        return None
    return text
