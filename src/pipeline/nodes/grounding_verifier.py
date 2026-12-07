"""Grounding verifier (FR-03, FR-06): fail closed.

Every draft claim must pass all of these deterministic checks against the passage it
cites, or it is removed:

1. the cited passage is one of the authorised evidence passages for this request;
2. the supporting quote really occurs in that passage (a near-miss quote is replaced by
   the passage's own best-matching sentence, never accepted as written);
3. every number in the claim occurs in the cited passage;
4. most of the claim's content words occur in the cited passage.

If no claim survives, the user gets an abstention instead of an unverified answer.
Citations are built here from registry metadata, so a citation can only ever point at a
passage that exists and was actually retrieved.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

from src.core.config import Settings
from src.core.text import CLAUSE_PREFIX, content_terms, normalise_ws, numeric_tokens, split_sentences
from src.pipeline.state import DraftClaim, PipelineState
from src.retrieval.hybrid import Passage
from src.schemas.document import LC_CONFLICT, LC_DRAFT, LC_NOT_YET_EFFECTIVE, LC_SUPERSEDED, LC_UNKNOWN, UNKNOWN
from src.schemas.response import ANSWERED, CONFLICT, NOT_FOUND, Citation, Claim

_CITATION_MARK = re.compile(r"\[\s*E?\d+\s*\]")


def _norm(text: str) -> str:
    return normalise_ws(text).lower().replace("“", '"').replace("”", '"').replace("’", "'").replace("‘", "'")


def locate_quote(quote: str, passage_text: str) -> str | None:
    """Return the passage's own text for this quote, or None if the quote is not really there."""
    if not quote.strip():
        return None
    haystack = normalise_ws(passage_text)
    position = _norm(haystack).find(_norm(quote))
    if position >= 0:
        return haystack[position: position + len(normalise_ws(quote))]
    # near miss (dropped article, changed punctuation): fall back to the closest real sentence
    best, best_ratio = None, 0.0
    for sentence in split_sentences(passage_text):
        ratio = SequenceMatcher(None, _norm(quote), _norm(sentence)).ratio()
        if ratio > best_ratio:
            best, best_ratio = sentence, ratio
    return best if best_ratio >= 0.85 else None


def term_support(claim: str, passage: Passage) -> float:
    terms = set(content_terms(_CITATION_MARK.sub(" ", claim)))
    terms = {t for t in terms if not t[0].isdigit()}
    if not terms:
        return 1.0
    available = set(content_terms(f"{passage.chunk.text} {passage.doc.title} {passage.chunk.section_title}"))
    return len(terms & available) / len(terms)


def clause_for(quote: str, passage_text: str) -> str | None:
    target = _norm(quote)[:60]
    for line in passage_text.splitlines():
        if target and target in _norm(line):
            match = CLAUSE_PREFIX.match(line)
            return match.group("num") if match and match.group("num") else None
    return None


def build_citation(ref: str, passage: Passage, quote: str) -> Citation:
    doc, chunk = passage.doc, passage.chunk
    clause = clause_for(quote, chunk.text)
    parts = [doc.label, f"section {chunk.section_label}"]
    if clause:
        parts.append(f"clause {clause}")
    if chunk.page_start is not None:
        parts.append(f"page {chunk.page_start}" if chunk.page_end in (None, chunk.page_start)
                     else f"pages {chunk.page_start}-{chunk.page_end}")
    return Citation(
        ref=ref, chunk_id=chunk.chunk_id, doc_id=doc.doc_id, title=doc.title, version=doc.version,
        effective_date=doc.effective_date, status=doc.status, lifecycle=doc.lifecycle,
        section=chunk.section_label, clause=clause, page=chunk.page_start, locator=", ".join(parts),
        quote=normalise_ws(quote), source_file=doc.source_file, content_hash=chunk.content_hash,
    )


def source_warnings(passages: list[Passage]) -> list[str]:
    """Version-status flags for every document that is actually cited."""
    warnings: list[str] = []
    seen: set[str] = set()
    for passage in passages:
        doc = passage.doc
        if doc.doc_id in seen:
            continue
        seen.add(doc.doc_id)
        if doc.lifecycle == LC_UNKNOWN:
            warnings.append(f"Version status unknown: {doc.label} has no recorded approval status"
                            + (", version" if doc.version == UNKNOWN else "")
                            + (" or effective date" if doc.effective_date == UNKNOWN else "")
                            + ". Confirm it is in force before relying on it.")
        elif doc.lifecycle == LC_SUPERSEDED:
            warnings.append(f"{doc.label} is SUPERSEDED ({doc.lifecycle_note}). It is cited because that version was requested.")
        elif doc.lifecycle == LC_DRAFT:
            warnings.append(f"{doc.label} is a DRAFT: not approved and not in force.")
        elif doc.lifecycle == LC_NOT_YET_EFFECTIVE:
            warnings.append(f"{doc.label} is approved but not yet in force ({doc.lifecycle_note}).")
        elif doc.lifecycle == LC_CONFLICT:
            warnings.append(f"Version conflict: {doc.lifecycle_note}.")
        elif doc.effective_date == UNKNOWN:
            warnings.append(f"{doc.label} is approved but its effective date is unknown.")
    return warnings


def make_grounding_verifier(settings: Settings):
    def grounding_verifier(state: PipelineState) -> dict:
        evidence = {p.chunk_id: p for p in state.get("evidence", [])}
        drafts: list[DraftClaim] = state.get("drafts", [])
        warnings = list(state.get("warnings", []))
        is_conflict = state.get("route") == "conflict"

        citations: list[Citation] = []
        refs: dict[tuple[str, str], str] = {}
        verified: list[tuple[DraftClaim, Claim]] = []
        rejected = 0
        for draft in drafts:
            passage = evidence.get(draft.chunk_ids[0]) if draft.chunk_ids else None
            claim_text = normalise_ws(_CITATION_MARK.sub("", draft.text))
            if passage is None:
                rejected += 1
                continue
            quote = locate_quote(draft.quote or claim_text, passage.chunk.text)
            numbers_ok = numeric_tokens(claim_text) <= numeric_tokens(passage.chunk.text)
            support = term_support(claim_text, passage)
            if quote is None or not numbers_ok or support < settings.min_claim_support:
                rejected += 1
                continue
            key = (passage.chunk_id, _norm(quote))
            if key not in refs:
                refs[key] = str(len(citations) + 1)
                citations.append(build_citation(refs[key], passage, quote))
            passage.used = True
            verified.append((draft, Claim(text=claim_text, citations=[refs[key]], support_score=round(support, 3))))

        if rejected:
            warnings.append(f"{rejected} generated statement(s) could not be verified against the cited passage and were removed.")

        main = [claim for draft, claim in verified if not draft.flagged]
        flagged = [claim for draft, claim in verified if draft.flagged]

        if is_conflict:
            if len(flagged) < 2:
                return {"status": NOT_FOUND, "route": "finalize", "claims": [], "citations": [], "warnings": warnings,
                        "answer": "The documents available to you do not establish that.",
                        "missing_evidence": "Conflicting passages were found but could not be verified, so no answer is given."}
            cited = [evidence[c.chunk_id] for c in citations]
            lines = [f"- {next(ci.title + (' v' + ci.version if ci.version != UNKNOWN else '') for ci in citations if ci.ref == claim.citations[0])}: "
                     f"{claim.text} [{claim.citations[0]}]" for claim in flagged]
            owners = sorted({p.doc.owner for p in cited if p.doc.owner != UNKNOWN})
            answer = ("The documents available to you give conflicting answers, and nothing establishes which one takes "
                      "precedence. They are shown separately and have not been combined:\n" + "\n".join(lines)
                      + "\nPlease confirm with the policy owner" + (f"s ({', '.join(owners)})" if owners else "") + ".")
            warnings.append("Conflict between current documents: " + "; ".join(c.detail for c in state.get("conflicts", []) if c.detail))
            return {"status": CONFLICT, "route": "finalize", "answer": answer, "claims": flagged, "citations": citations,
                    "warnings": warnings + source_warnings(cited)}

        if not main:
            return {"status": NOT_FOUND, "route": "finalize", "claims": [], "citations": [], "warnings": warnings,
                    "answer": "The documents available to you do not establish that.",
                    "missing_evidence": "A draft answer was produced but none of its statements could be verified against "
                                        "the retrieved passages, so it was withheld."}

        answer = " ".join(f"{claim.text.rstrip()} [{', '.join(claim.citations)}]" for claim in main)
        used_refs = {r for claim in main for r in claim.citations}
        cited = [evidence[c.chunk_id] for c in citations if c.ref in used_refs]
        warnings.extend(source_warnings(cited))
        # versions of the cited policies that were deliberately left out
        notes = state.get("version_notes", {})
        for family in dict.fromkeys(p.doc.family_id for p in cited):
            warnings.extend(notes.get(family, []))
        primary_label = cited[0].doc.label if cited else "the source cited above"
        for claim in flagged:
            citation = next(c for c in citations if c.ref == claim.citations[0])
            warnings.append(f"A document of unknown version status says something different: {citation.title} states "
                            f"\"{claim.text}\" [{citation.ref}]. The answer above relies on {primary_label}; "
                            "confirm with the policy owner if this matters.")
        return {"status": ANSWERED, "route": "finalize", "answer": answer, "claims": main + flagged,
                "citations": citations, "warnings": warnings}

    return grounding_verifier
