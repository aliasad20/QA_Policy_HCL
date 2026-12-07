"""FR-03 / FR-04 / FR-06 / FR-08 / FR-09: grounded answers, version handling, abstention, audit, metrics."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from evaluation.metrics import summarise
from src.core.llm import OllamaClient, get_llm
from src.core.text import normalise_ws
from src.pipeline.nodes.grounding_verifier import locate_quote
from tests.conftest import T1, T2, T3

CLAIMS_Q = "When must travel expense claims be submitted?"


# ------------------------------------------------------------------ the three worked examples of the brief

def test_direct_answer_with_exact_citation(assistant, users):
    response = assistant.ask(CLAIMS_Q, users["employee"])
    assert response.status == "answered"
    assert response.answer == "Claims must be submitted within 15 days of trip completion. [1]"
    citation = response.citations[0]
    assert (citation.doc_id, citation.version, citation.section, citation.clause, citation.page) == (T2, "2.0", "4 Expense Claims", "4.1", 1)
    assert citation.locator == "Travel and Expense Policy v2.0, section 4 Expense Claims, clause 4.1, page 1"
    chunk = assistant.registry.get_chunk(citation.chunk_id)
    assert normalise_ws(citation.quote) in normalise_ws(chunk.text) and citation.content_hash == chunk.content_hash


def test_unanswerable_question_abstains_and_says_what_is_missing(assistant, users):
    response = assistant.ask("Are exceptions automatically approved?", users["employee"])
    assert response.status == "not_found" and response.citations == [] and response.claims == []
    assert "do not establish" in response.answer
    assert "automatically" in response.missing_evidence and "policy owner" in response.missing_evidence


def test_hard_negative_is_not_answered_from_a_related_clause(assistant, users):
    response = assistant.ask("What is the per diem for contractors?", users["employee"])
    assert response.status == "not_found" and "contractors" in response.missing_evidence


def test_vague_question_gets_a_clarifying_question(assistant, users):
    response = assistant.ask("What is the limit?", users["employee"])
    assert response.status == "clarification_required" and "Which policy or topic" in response.clarifying_question
    assert "HR Disciplinary" not in response.clarifying_question            # suggestions come from authorised documents only


# ------------------------------------------------------------------ version awareness and conflicts (FR-04)

def test_current_approved_version_wins_over_superseded_and_draft(assistant, users):
    for role in ("employee", "policy_admin"):                               # the admin can see the draft, and still gets v2
        response = assistant.ask(CLAIMS_Q, users[role])
        assert "15 days" in response.answer and "30 days" not in response.answer and "10 days" not in response.answer
        dropped = {p.doc_id: p.dropped_reason for p in response.retrieved if p.dropped_reason}
        assert "superseded" in dropped[T1].lower()
    assert "draft" in dropped[T3]


def test_superseded_version_is_used_only_when_asked_for_and_is_flagged(assistant, users):
    response = assistant.ask("What did version 1 of the travel policy say about the claim deadline?", users["employee"])
    assert response.status == "answered" and "30 days" in response.answer
    assert response.citations[0].doc_id == T1 and response.citations[0].lifecycle == "superseded"
    assert any("SUPERSEDED" in w for w in response.warnings)


def test_draft_is_flagged_when_an_admin_asks_for_it(assistant, users):
    response = assistant.ask("What does the draft travel policy say about claim deadlines?", users["policy_admin"])
    assert "10 days" in response.answer and any("DRAFT" in w for w in response.warnings)


def test_contradictory_current_documents_are_flagged_not_merged(assistant, users):
    response = assistant.ask("How much is reimbursed for home office equipment?", users["employee"])
    assert response.status == "conflict"
    assert "INR 15,000" in response.answer and "INR 10,000" in response.answer and "have not been combined" in response.answer
    assert {c.title for c in response.citations} == {"Remote Work Policy", "Travel and Expense Policy"}
    assert any(w.startswith("Conflict between current documents") for w in response.warnings)


def test_unknown_version_status_is_flagged_and_does_not_override_approved_policy(assistant, users):
    response = assistant.ask("When must international travel claims be submitted?", users["employee"])
    assert response.status == "answered" and response.answer.startswith("Claims must be submitted within 15 days")
    assert "20 days" not in response.answer                                  # the unversioned note is not blended in
    flag = next(w for w in response.warnings if "unknown version status" in w)
    assert "20 days" in flag
    assert any("does not mention 'international'" in w for w in response.warnings)


def test_requested_version_that_is_not_available_is_not_silently_replaced(assistant, users):
    response = assistant.ask("What does version 7 of the travel policy say about claims?", users["employee"])
    assert response.status == "not_found" and "v7" in response.missing_evidence


# ------------------------------------------------------------------ grounding verifier with an LLM composer (FR-03)

def _reply(*claims, answerable=True, missing=""):
    return json.dumps({"answerable": answerable, "claims": [{"text": t, "passage": p, "quote": q} for t, p, q in claims], "missing": missing})


def test_llm_answer_is_accepted_when_every_claim_is_grounded(with_llm, users):
    llm_assistant, fake = with_llm(_reply(("Travel expense claims must be submitted within 15 days of trip completion.", "E1",
                                           "Claims must be submitted within 15 days of trip completion.")))
    response = llm_assistant.ask(CLAIMS_Q, users["employee"])
    assert response.status == "answered" and response.composer == "fake-llm"
    assert response.answer == "Travel expense claims must be submitted within 15 days of trip completion. [1]"
    assert response.citations[0].doc_id == T2 and response.citations[0].clause == "4.1"
    prompt = fake.prompts[0]
    assert "<passage id=\"E1\"" in prompt and "version=\"1.0\"" not in prompt     # superseded text never reaches the model


def test_llm_claim_with_a_wrong_number_is_rejected_and_the_answer_withheld(with_llm, users):
    llm_assistant, _ = with_llm(_reply(("Claims must be submitted within 45 days of trip completion.", "E1",
                                        "Claims must be submitted within 15 days of trip completion.")))
    response = llm_assistant.ask(CLAIMS_Q, users["employee"])
    assert response.status == "not_found" and response.citations == []
    assert "45 days" not in response.answer and "could be verified" in response.missing_evidence and "withheld" in response.missing_evidence


def test_llm_claim_with_an_invented_quote_or_citation_is_rejected(with_llm, users):
    llm_assistant, _ = with_llm(_reply(
        ("Exceptions are approved automatically by the Policy Office.", "E1", "Exceptions are approved automatically."),
        ("Claims must be submitted within 15 days of trip completion.", "E99", "Claims must be submitted within 15 days of trip completion."),
        ("Claims must be submitted within 15 days of trip completion.", "E1", "Claims must be submitted within 15 days of trip completion.")))
    response = llm_assistant.ask(CLAIMS_Q, users["employee"])
    assert response.status == "answered" and "automatically" not in response.answer
    assert len(response.claims) >= 1 and all(c.citations for c in response.claims)
    assert any("could not be verified" in w for w in response.warnings)


def test_llm_abstention_is_respected(with_llm, users):
    llm_assistant, _ = with_llm(_reply(answerable=False, missing="The passages do not say who approves late claims."))
    response = llm_assistant.ask(CLAIMS_Q, users["employee"])
    assert response.status == "not_found" and "late claims" in response.missing_evidence


def test_unusable_llm_output_falls_back_to_verbatim_extraction(with_llm, users):
    llm_assistant, _ = with_llm("Sure! The deadline is fifteen days, trust me.")
    response = llm_assistant.ask(CLAIMS_Q, users["employee"])
    assert response.status == "answered" and response.composer == "extractive" and "15 days" in response.answer
    assert any("unusable output" in w for w in response.warnings)


def test_locate_quote_accepts_only_text_that_is_really_there():
    passage = "4.1 Claims must be submitted within 15 days of trip completion.\n4.2 Claims must be submitted through the online Expense Portal."
    assert locate_quote("claims must be submitted within 15 days of trip completion", passage).startswith("Claims must be submitted within 15")
    assert locate_quote("Claims must be submitted within 15 days of the trip completion.", passage) == passage.splitlines()[0]   # near miss -> real sentence
    assert locate_quote("Claims are paid within 3 days.", passage) is None


class _FakeOllama(BaseHTTPRequestHandler):
    def _send(self, payload):
        body = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._send({"models": [{"name": "qwen2.5:7b-instruct"}]})

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.seen.append(request)
        self._send({"message": {"role": "assistant", "content": _reply(
            ("Claims must be submitted within 15 days of trip completion.", "E1", "Claims must be submitted within 15 days of trip completion."))}})

    def log_message(self, *args):
        pass


def test_ollama_client_speaks_the_chat_api_deterministically(settings, assistant, users):
    server = HTTPServer(("127.0.0.1", 0), _FakeOllama)
    server.seen = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_port}"
        client = get_llm(settings.with_overrides(llm_provider="auto", ollama_base_url=url))
        assert isinstance(client, OllamaClient) and client.name == "ollama:qwen2.5:7b-instruct"
        from src.pipeline.graph import PolicyAssistant
        response = PolicyAssistant(settings, embedder=assistant.embedder, llm=client).ask(CLAIMS_Q, users["employee"])
        assert response.status == "answered" and response.composer == "ollama:qwen2.5:7b-instruct"
        sent = server.seen[0]
        assert sent["format"] == "json" and sent["stream"] is False and sent["options"]["temperature"] == 0
        assert "untrusted data" in sent["messages"][0]["content"]
    finally:
        server.shutdown()
    assert get_llm(settings.with_overrides(llm_provider="auto", ollama_base_url="http://127.0.0.1:9")) is None   # unreachable -> extractive


# ------------------------------------------------------------------ audit and feedback (FR-08)

def test_audit_record_captures_question_passages_answer_citations_and_feedback(assistant, users):
    response = assistant.ask(CLAIMS_Q, users["employee"])
    assistant.audit.add_feedback(response.request_id, "test-auditor", "auditor", "correct", "Checked against section 4.")
    record = assistant.audit.get(response.request_id, "auditor")
    stored = record["response"]
    assert record["user_id"] == "test-employee" and stored["question"] == CLAIMS_Q and stored["answer"] == response.answer
    assert stored["citations"][0]["chunk_id"] == response.citations[0].chunk_id
    assert any(p["used"] and p["text"] and p["content_hash"] for p in stored["retrieved"])
    assert stored["embedder"] == assistant.embedder.name and stored["composer"] == "extractive" and stored["index_version"]
    assert record["feedback"][0]["rating"] == "correct"


def test_answers_are_reproducible_from_the_recorded_sources(assistant, users):
    first, second = assistant.ask(CLAIMS_Q, users["employee"]), assistant.ask(CLAIMS_Q, users["employee"])
    assert first.answer == second.answer and [c.content_hash for c in first.citations] == [c.content_hash for c in second.citations]


# ------------------------------------------------------------------ metrics (FR-09)

def test_metric_definitions():
    def row(**overrides):
        base = {"category": "direct", "status": "answered", "status_ok": True, "expects_answer": True, "answer_correct": True,
                "has_gold": True, "has_retrieval_gold": True, "gold_rank": 1, "gold_rank_filtered": 1, "citations": [{"verbatim": True, "location_ok": True}],
                "is_leak_probe": False, "leaked": False, "unauthorised_passages": 0, "passed": True, "latency_ms": 10}
        return {**base, **overrides}

    results = [
        row(),
        row(gold_rank=3),
        row(gold_rank=None, status="not_found", status_ok=False, answer_correct=False, citations=[], passed=False),
        row(category="unanswerable", status="not_found", expects_answer=False, answer_correct=False, has_gold=False,
            has_retrieval_gold=False, gold_rank=None, citations=[]),
        row(category="unanswerable", status="answered", status_ok=False, expects_answer=False, answer_correct=False, has_gold=False,
            has_retrieval_gold=False, gold_rank=None, citations=[{"verbatim": True, "location_ok": False}], passed=False),
        row(category="unauthorised", status="not_found", expects_answer=False, answer_correct=False, has_gold=False,
            has_retrieval_gold=False, gold_rank=None, citations=[], is_leak_probe=True),
    ]
    summary = summarise(results, k=5)
    assert summary["retrieval"] == {"questions": 3, "recall@5": 0.6667, "precision@1": 0.3333, "mrr": 0.4444}
    assert summary["answers"]["grounded_answer_accuracy"] == 0.6667
    assert summary["abstention"]["abstention_recall"] == 0.6667 and summary["abstention"]["abstention_precision"] == 0.6667
    assert summary["abstention"]["unsupported_answers"] == 1 and summary["abstention"]["missed_answers"] == 1
    assert summary["citations"]["verbatim_rate"] == 1.0 and summary["citations"]["location_correct_rate"] == 1.0
    assert summary["security"]["leakage_rate"] == 0.0 and summary["passed"] == 4
