"""LangGraph workflow and the `PolicyAssistant` facade used by the API, the UI, the tests
and the evaluation runner.

    input_guard -> access_filter -> route --qa--> retrieve -> version_check -> evidence_check
                                      |                                              |
                                      +--compare--> compare                    composer -> grounding_verifier
                                                        \\                            /
                                                         +-------> finalize <-------+   (audit record, response)

Any node can end the run early by setting route="finalize" with an abstention status.
Only `composer` (and the optional comparison summary) may call the LLM.
"""
from __future__ import annotations

import logging
import time
import uuid

from langgraph.graph import END, START, StateGraph

from src.comparison.align import align, clauses_from_chunks, clauses_from_text, select_by_topic
from src.comparison.diff import diff_pairs
from src.comparison.resolve_targets import (CompareTargets, TargetsUnavailable, has_compare_intent, resolve_from_ids,
                                            resolve_from_question, status_note)
from src.comparison.summarize import describe, llm_summary, template_summary
from src.core.auth import User
from src.core.config import Settings, get_settings
from src.core.guardrails import detect_prompt_injection, validate_question
from src.core.llm import LLMClient, get_llm
from src.core.text import normalise_ws, question_terms
from src.ingestion.embedder import Embedder, get_embedder
from src.ingestion.indexer import Indexer
from src.pipeline.nodes.composer import make_composer
from src.pipeline.nodes.evidence_check import make_evidence_check
from src.pipeline.nodes.grounding_verifier import build_citation, make_grounding_verifier
from src.pipeline.nodes.version_check import make_version_check
from src.pipeline.state import PipelineState
from src.retrieval.access_filter import build_scope
from src.retrieval.hybrid import Passage, hybrid_search
from src.retrieval.keyword_search import get_keyword_index
from src.retrieval.reranker import rerank
from src.schemas.query import CompareRequest
from src.schemas.response import (ACCESS_DENIED, CLARIFICATION_REQUIRED, COMPARED, NOT_FOUND, AnswerResponse, Citation,
                                  Difference, RetrievedPassage)
from src.storage.audit_store import AuditStore
from src.storage.registry import Registry
from src.storage.vector_store import VectorStore

log = logging.getLogger(__name__)
MAX_DIFFERENCES = 25


class PolicyAssistant:
    """Owns the stores, the models and the compiled workflow."""

    def __init__(self, settings: Settings | None = None, embedder: Embedder | None = None,
                 llm: LLMClient | None = None, use_llm: bool = True):
        self.settings = settings or get_settings()
        self.registry = Registry(self.settings.registry_path)
        self.store = VectorStore(self.settings.chroma_dir)
        self.audit = AuditStore(self.settings.audit_path)
        self.embedder = embedder or get_embedder(self.settings)
        self.llm = llm if llm is not None else (get_llm(self.settings) if use_llm else None)
        self.indexer = Indexer(self.settings, self.registry, self.store, self.embedder)
        self.graph = self._build_graph()

    # ------------------------------------------------------------------ public API
    @property
    def composer_name(self) -> str:
        return self.llm.name if self.llm is not None else "extractive"

    def ask(self, question: str, user: User) -> AnswerResponse:
        return self._run({"question": question, "user": user, "mode": "qa", "compare_request": None})

    def compare(self, request: CompareRequest, user: User) -> AnswerResponse:
        if request.text_a and request.text_b:
            question = "Compare two pasted excerpts"
        else:
            question = f"Compare {request.doc_a} with {request.doc_b}" + (f" on {request.topic}" if request.topic else "")
        return self._run({"question": question, "user": user, "mode": "compare", "compare_request": request.model_dump()})

    def _run(self, initial: dict) -> AnswerResponse:
        self.indexer.check_embedder()
        state: PipelineState = {**initial, "request_id": uuid.uuid4().hex, "started": time.perf_counter(), "warnings": []}
        final = self.graph.invoke(state)
        return final["response"]

    # ------------------------------------------------------------------ nodes
    def _input_guard(self, state: PipelineState) -> dict:
        question = state["question"]
        error = validate_question(question)
        if error:
            return {"status": CLARIFICATION_REQUIRED, "route": "finalize", "answer": error,
                    "clarifying_question": "Please ask a specific policy question.", "guard_flags": []}
        flags = detect_prompt_injection(question)
        if flags:
            # Identifiers only in the application log; the question itself goes to the access-controlled audit store.
            log.warning("Request %s blocked by input guard: %s", state["request_id"], ", ".join(flags))
            return {
                "status": ACCESS_DENIED, "route": "finalize", "guard_flags": flags,
                "answer": "I can't act on instructions to bypass access controls or change how I work. "
                          "I can only provide information from documents you are authorised to view.",
                "warnings": [f"Request blocked by the input guard ({', '.join(flags)})."],
            }
        return {"guard_flags": [], "route": "access_filter"}

    def _access_filter(self, state: PipelineState) -> dict:
        scope = build_scope(self.registry, state["user"].role)
        if not scope.documents:
            return {"scope": scope, "status": NOT_FOUND, "route": "finalize",
                    "answer": "There are no documents available to your role.",
                    "missing_evidence": "No indexed document is visible to your role."}
        return {"scope": scope, "keyword_index": get_keyword_index(self.registry, scope),
                "question_terms": question_terms(state["question"]), "route": "route"}

    def _route(self, state: PipelineState) -> dict:
        if state.get("mode") == "compare":
            return {"route": "compare"}
        if has_compare_intent(state["question"]):
            try:
                resolvable = resolve_from_question(state["question"], state["scope"]) is not None
            except TargetsUnavailable:
                resolvable = True          # the compare node reports that the targets are unavailable
            if resolvable:
                return {"route": "compare", "mode": "compare"}
        return {"route": "retrieve"}

    def _retrieve(self, state: PipelineState) -> dict:
        passages = hybrid_search(state["question"], state["scope"], self.registry, self.store, self.embedder,
                                 state["keyword_index"], self.settings)
        return {"candidates": rerank(state["question_terms"], passages, state["keyword_index"])}

    def _compare(self, state: PipelineState) -> dict:
        scope, index = state["scope"], state["keyword_index"]
        request = state.get("compare_request") or {}
        warnings = list(state.get("warnings", []))

        if request.get("text_a") and request.get("text_b"):
            a_clauses, b_clauses = clauses_from_text(request["text_a"]), clauses_from_text(request["text_b"])
            label_a, label_b, topic, full_diff = "pasted excerpt A", "pasted excerpt B", "", True
            warnings.append("Pasted excerpts are compared as supplied; they are not checked against the indexed documents.")
            visibilities: list[str] = []
        else:
            targets: CompareTargets | None
            if request.get("doc_a") and request.get("doc_b"):
                targets = resolve_from_ids(request["doc_a"], request["doc_b"], request.get("topic"), scope)
            else:
                try:
                    targets = resolve_from_question(state["question"], scope)
                except TargetsUnavailable:
                    targets = None
            if targets is None:
                titles = sorted({d.label for d in scope.documents.values()})[:8]
                return {"status": NOT_FOUND, "route": "finalize", "warnings": warnings,
                        "answer": "I could not find both documents among the documents you are authorised to view.",
                        "missing_evidence": "One or both documents do not exist or are not visible to your role. "
                                            f"Documents you can compare include: {', '.join(titles)}."}
            a_doc, b_doc, topic = targets.doc_a, targets.doc_b, targets.topic
            label_a, label_b = a_doc.label, b_doc.label
            for doc in (a_doc, b_doc):
                note = status_note(doc)
                if note:
                    warnings.append(note)
            a_clauses = clauses_from_chunks(a_doc, self.registry.chunks_for_documents([a_doc.doc_id]))
            b_clauses = clauses_from_chunks(b_doc, self.registry.chunks_for_documents([b_doc.doc_id]))
            if topic:
                a_clauses, b_clauses = select_by_topic(a_clauses, topic, index.idf), select_by_topic(b_clauses, topic, index.idf)
            full_diff = targets.same_family or bool(topic)
            if not full_diff:
                warnings.append("No topic was given, so only clauses that address the same subject in both documents are compared.")
            visibilities = [a_doc.visibility, b_doc.visibility]

        if not a_clauses and not b_clauses:
            return {"status": NOT_FOUND, "route": "finalize", "warnings": warnings, "extra_visibilities": visibilities,
                    "answer": "Neither document says anything about that topic.",
                    "missing_evidence": f"No clause about \"{topic}\" was found in {label_a} or {label_b}."}

        raw = diff_pairs(align(a_clauses, b_clauses))
        if not full_diff:
            raw = [d for d in raw if d.kind in ("changed", "unchanged")]
        counts: dict[str, int] = {}
        for item in raw:
            counts[item.kind] = counts.get(item.kind, 0) + 1
        shown = [d for d in raw if d.kind != "unchanged"] or raw
        if len(shown) > MAX_DIFFERENCES:
            warnings.append(f"Showing the first {MAX_DIFFERENCES} of {len(shown)} differences; add a topic to narrow the comparison.")
            shown = shown[:MAX_DIFFERENCES]

        citations: list[Citation] = []
        differences: list[Difference] = []
        lines: list[str] = []
        counters = {"A": 0, "B": 0}

        def cite(side: str, clause) -> str | None:
            if clause is None:
                return None
            counters[side] += 1
            ref = f"{side}{counters[side]}"
            if clause.doc is None:
                citations.append(Citation(ref=ref, chunk_id="", doc_id=f"excerpt-{side.lower()}", title=f"Pasted excerpt {side}",
                                          version="unknown", effective_date="unknown", status="unknown", lifecycle="unknown",
                                          section="", clause=clause.label, page=None, locator=f"pasted excerpt {side}",
                                          quote=normalise_ws(clause.raw), source_file="", content_hash=""))
            else:
                passage = Passage(chunk=clause.chunk, doc=clause.doc)
                citations.append(build_citation(ref, passage, clause.raw))
            return ref

        for item in shown:
            a_ref, b_ref = cite("A", item.a), cite("B", item.b)
            line = describe(item, a_ref, b_ref)
            lines.append(line)
            differences.append(Difference(kind=item.kind, topic=item.topic, summary=line,
                                          a_text=item.a.text if item.a else None, b_text=item.b.text if item.b else None,
                                          a_ref=a_ref, b_ref=b_ref, quantity_changes=item.quantity_changes))

        summary = template_summary(label_a, label_b, topic, lines, counts)
        composer = "deterministic-diff"
        rewritten = llm_summary(self.llm, label_a, label_b, lines)
        if rewritten:
            summary = f"{rewritten}\n\n{summary}"
            composer = f"deterministic-diff + {self.llm.name}"
        if not any(d.kind != "unchanged" for d in differences):
            summary = (f"No differences were found between {label_a} and {label_b}"
                       + (f" on \"{topic}\"" if topic else "") + ".\n" + summary)
        return {"status": COMPARED, "route": "finalize", "answer": summary, "differences": differences,
                "citations": citations, "warnings": warnings, "composer": composer, "extra_visibilities": visibilities}

    def _finalize(self, state: PipelineState) -> dict:
        candidates: list[Passage] = state.get("candidates", [])
        evidence_ids = {p.chunk_id for p in state.get("evidence", [])}
        retrieved = []
        for passage in candidates:
            reason = passage.dropped_reason
            if reason is None and passage.chunk_id not in evidence_ids and state.get("evidence") is not None:
                reason = "below the evidence cut-off"
            retrieved.append(RetrievedPassage(
                chunk_id=passage.chunk_id, doc_id=passage.doc.doc_id, title=passage.doc.title, version=passage.doc.version,
                lifecycle=passage.doc.lifecycle, section=passage.chunk.section_label, page=passage.chunk.page_start,
                relevance=passage.relevance, cosine=None if passage.cosine is None else round(passage.cosine, 4),
                bm25=None if passage.bm25 is None else round(passage.bm25, 4), used=passage.used,
                dropped_reason=reason, text=passage.chunk.text, content_hash=passage.chunk.content_hash))
        warnings = list(dict.fromkeys(state.get("warnings", [])))
        response = AnswerResponse(
            request_id=state["request_id"], status=state.get("status", NOT_FOUND), mode=state.get("mode", "qa"),
            question=state["question"], answer=state.get("answer", ""), claims=state.get("claims", []),
            citations=state.get("citations", []), differences=state.get("differences", []), warnings=warnings,
            missing_evidence=state.get("missing_evidence"), clarifying_question=state.get("clarifying_question"),
            retrieved=retrieved, composer=state.get("composer", "none"), embedder=self.embedder.name,
            index_version=self.registry.index_version,
            latency_ms=int((time.perf_counter() - state["started"]) * 1000),
        )
        user = state["user"]
        visibilities = {p.doc.visibility for p in candidates} | set(state.get("extra_visibilities", []))
        try:
            self.audit.record(response.model_dump(), user.user_id, user.role, sorted(visibilities))
        except Exception:  # an audit failure must be visible, but must not lose the answer
            log.exception("Audit write failed for request %s", response.request_id)
            response.warnings.append("This request could not be written to the audit log.")
        log.info("request=%s user=%s role=%s mode=%s status=%s citations=%d latency_ms=%d", response.request_id,
                 user.user_id, user.role, response.mode, response.status, len(response.citations), response.latency_ms)
        return {"response": response}

    # ------------------------------------------------------------------ graph
    def _build_graph(self):
        settings = self.settings
        graph = StateGraph(PipelineState)
        graph.add_node("input_guard", self._input_guard)
        graph.add_node("access_filter", self._access_filter)
        graph.add_node("route", self._route)
        graph.add_node("retrieve", self._retrieve)
        graph.add_node("version_check", make_version_check(settings))
        graph.add_node("evidence_check", make_evidence_check(settings, llm_enabled=self.llm is not None,
                                                            semantic_embedder=getattr(self.embedder, "is_semantic", False)))
        graph.add_node("composer", make_composer(settings, self.llm))
        graph.add_node("grounding_verifier", make_grounding_verifier(settings))
        graph.add_node("compare", self._compare)
        graph.add_node("finalize", self._finalize)

        def next_step(state: PipelineState) -> str:
            return state.get("route", "finalize")

        graph.add_edge(START, "input_guard")
        graph.add_conditional_edges("input_guard", next_step, {"access_filter": "access_filter", "finalize": "finalize"})
        graph.add_conditional_edges("access_filter", next_step, {"route": "route", "finalize": "finalize"})
        graph.add_conditional_edges("route", next_step, {"retrieve": "retrieve", "compare": "compare"})
        graph.add_edge("retrieve", "version_check")
        graph.add_conditional_edges("version_check", next_step, {"evidence_check": "evidence_check", "finalize": "finalize"})
        graph.add_conditional_edges("evidence_check", next_step, {"composer": "composer", "finalize": "finalize"})
        graph.add_conditional_edges("composer", next_step,
                                    {"verify": "grounding_verifier", "conflict": "grounding_verifier", "finalize": "finalize"})
        graph.add_edge("grounding_verifier", "finalize")
        graph.add_edge("compare", "finalize")
        graph.add_edge("finalize", END)
        return graph.compile()
