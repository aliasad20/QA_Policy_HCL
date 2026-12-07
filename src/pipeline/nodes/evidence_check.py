"""Evidence sufficiency check (FR-06).

Decides, before any answer is written, whether the authorised passages can support one.
If not, the pipeline abstains and says what is missing, or asks a clarifying question
when the question itself is too vague to search for.
"""
from __future__ import annotations

from src.core.config import Settings
from src.core.text import GENERIC_TERMS, term_display_map
from src.pipeline.state import PipelineState
from src.schemas.document import LC_CURRENT, UNKNOWN
from src.schemas.response import CLARIFICATION_REQUIRED, NOT_FOUND


def is_vague(question_terms: list[str]) -> bool:
    """True when the question names no topic (only generic words such as 'limit' or 'deadline')."""
    specific = [t for t in set(question_terms) if t not in GENERIC_TERMS and not t[0].isdigit()]
    return not specific


def make_evidence_check(settings: Settings, llm_enabled: bool, semantic_embedder: bool):
    def evidence_check(state: PipelineState) -> dict:
        question = state["question"]
        scope = state["scope"]
        terms = state["question_terms"]
        evidence = state.get("evidence", [])
        support = state.get("support", [])

        if is_vague(terms):
            titles = sorted({d.title for d in scope.documents.values() if d.lifecycle == LC_CURRENT})[:6]
            hint = f" For example: {', '.join(titles)}." if titles else ""
            return {
                "status": CLARIFICATION_REQUIRED, "route": "finalize",
                "answer": "I need a little more detail before I can look this up.",
                "clarifying_question": f"Which policy or topic do you mean?{hint}",
            }

        best_sentence = support[0] if support else None
        best_passage = max(evidence, key=lambda p: p.coverage, default=None)
        sentence_ok = any(s.is_answer_evidence(settings.min_sentence_support, settings.strict_term_coverage) for s in support)
        # With an LLM composer a passage can be enough even when no single sentence is,
        # because the model can combine clauses; the grounding verifier still checks the result.
        passage_ok = llm_enabled and best_passage is not None and (
            best_passage.coverage >= settings.min_chunk_support
            or (semantic_embedder and (best_passage.cosine or 0.0) >= settings.min_semantic_similarity
                and best_passage.coverage >= 0.3))
        if sentence_ok or passage_ok or state.get("conflicts"):
            return {"route": "composer"}

        display = term_display_map(question)
        if best_sentence is not None:
            closest = best_sentence.passage
            missing = [display.get(t, t) for t in (best_sentence.specific_missing or best_sentence.missing)]
            owner = closest.doc.owner
            detail = (f"The closest passage is {closest.doc.label}, section {closest.chunk.section_label}, "
                      f"but it does not establish this"
                      + (f" (it says nothing about: {', '.join(repr(m) for m in missing[:5])})" if missing else "") + ".")
            contact = (f" Please check the relevant policy or ask the policy owner"
                       + (f" ({owner})" if owner != UNKNOWN else "") + ".")
        else:
            detail, contact = "No passage on this topic was found.", " Please ask the policy owner."
        return {
            "status": NOT_FOUND, "route": "finalize",
            "answer": "The documents available to you do not establish that.",
            "missing_evidence": detail + contact,
        }

    return evidence_check
