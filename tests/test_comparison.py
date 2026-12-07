"""FR-05: clause comparison between versions, between documents and between excerpts."""
from __future__ import annotations

import json

from src.comparison.align import align, clauses_from_text
from src.comparison.diff import diff_pairs, quantity_changes
from src.comparison.resolve_targets import has_compare_intent, resolve_from_question
from src.retrieval.access_filter import build_scope
from src.schemas.query import CompareRequest
from tests.conftest import T1, T2, T3


def test_quantity_changes_are_detected_per_unit():
    assert quantity_changes("within 30 days of trip completion", "within 15 days of trip completion") == ["30 days -> 15 days"]
    assert quantity_changes("above INR 1,000", "above INR 500") == ["INR 1,000 -> INR 500"]
    assert quantity_changes("within 15 days", "within 15 calendar days") == []


def test_align_and_diff_on_plain_text():
    a = clauses_from_text("4.1 Claims must be submitted within 30 days of trip completion.\n4.2 Claims need a paper form.")
    b = clauses_from_text("4.1 Claims must be submitted within 15 days of trip completion.\n4.5 Corporate cards must be reconciled monthly.")
    differences = diff_pairs(align(a, b))
    kinds = [d.kind for d in differences]
    assert kinds == ["changed", "only_in_b", "only_in_a"]
    assert differences[0].quantity_changes == ["30 days -> 15 days"]


def test_question_is_resolved_to_two_versions_of_one_policy(assistant):
    scope = build_scope(assistant.registry, "employee")
    assert has_compare_intent("Compare travel policy v1 and v2 on expense claims")
    targets = resolve_from_question("Compare travel policy v1 and v2 on expense claims", scope)
    assert (targets.doc_a.doc_id, targets.doc_b.doc_id, targets.same_family) == (T1, T2, True)
    assert targets.topic == "claims"
    assert not has_compare_intent("When must travel expense claims be submitted?")


def test_version_comparison_reports_supported_differences_with_citations(assistant, users):
    response = assistant.ask("Compare travel policy v1 and v2 on expense claims", users["employee"])
    assert response.status == "compared" and response.mode == "compare"
    changed = [d for d in response.differences if d.kind == "changed"]
    assert any(d.quantity_changes == ["30 days -> 15 days"] for d in changed)
    assert any(d.quantity_changes == ["INR 1,000 -> INR 500"] for d in changed)
    by_ref = {c.ref: c for c in response.citations}
    first = next(d for d in changed if d.quantity_changes == ["30 days -> 15 days"])
    assert by_ref[first.a_ref].doc_id == T1 and by_ref[first.b_ref].doc_id == T2
    assert by_ref[first.a_ref].clause == "4.1" and "30 days" in by_ref[first.a_ref].quote
    assert any("superseded" in w.lower() for w in response.warnings)          # the outdated side is labelled


def test_what_changed_compares_current_with_the_version_it_superseded(assistant, users):
    response = assistant.ask("What changed in the travel policy?", users["employee"])
    assert response.status == "compared"
    assert {c.doc_id for c in response.citations} == {T1, T2}
    assert any(d.kind == "only_in_b" and "Exceptions" in d.topic for d in response.differences)


def test_cross_document_comparison(assistant, users):
    response = assistant.ask("Compare the remote work policy and the travel policy on home office equipment", users["employee"])
    assert response.status == "compared"
    change = next(d for d in response.differences if d.kind == "changed")
    assert change.quantity_changes == ["INR 15,000 -> INR 10,000"]
    assert {c.title for c in response.citations} == {"Remote Work Policy", "Travel and Expense Policy"}


def test_structured_comparison_endpoint_shape(assistant, users):
    request = CompareRequest(doc_a=T1, doc_b=T2, topic="hotel accommodation")
    response = assistant.compare(request, users["employee"])
    assert response.status == "compared" and "INR 5,000 -> INR 7,000" in response.answer
    assert any(d.kind == "only_in_b" and "USD 180" in d.b_text for d in response.differences)


def test_pasted_excerpts_are_compared_and_labelled_unverified(assistant, users):
    request = CompareRequest(text_a="Claims must be submitted within 30 days of trip completion.",
                             text_b="Claims must be submitted within 15 days of trip completion.")
    response = assistant.compare(request, users["employee"])
    assert response.status == "compared" and "30 days -> 15 days" in response.answer
    assert any("not checked against the indexed documents" in w for w in response.warnings)


def test_comparison_with_a_restricted_version_reveals_nothing(assistant, users):
    asked = assistant.ask("Compare travel policy v2 and v3 on expense claims", users["employee"])
    payload = json.dumps(asked.model_dump())
    assert asked.status == "not_found" and asked.citations == []
    assert T3 not in payload and "within 10 days of trip completion" not in payload

    # By id: a restricted document and a document that does not exist get the same reply.
    restricted = assistant.compare(CompareRequest(doc_a=T2, doc_b=T3), users["employee"])
    missing = assistant.compare(CompareRequest(doc_a=T2, doc_b="no-such-policy-v9.9"), users["employee"])
    assert restricted.status == missing.status == "not_found"
    assert (restricted.answer, restricted.missing_evidence) == (missing.answer, missing.missing_evidence)
    assert restricted.citations == [] and "within 10 days of trip completion" not in json.dumps(restricted.model_dump())


def test_admin_comparison_with_draft_is_flagged(assistant, users):
    response = assistant.ask("Compare travel policy v2 and v3 on expense claims", users["policy_admin"])
    assert response.status == "compared"
    assert any(d.quantity_changes == ["15 days -> 10 days"] for d in response.differences)
    assert any("DRAFT" in w for w in response.warnings)


def test_topic_absent_from_both_documents_is_an_abstention(assistant, users):
    response = assistant.compare(CompareRequest(doc_a=T1, doc_b=T2, topic="cryptocurrency"), users["employee"])
    assert response.status == "not_found" and response.differences == []
