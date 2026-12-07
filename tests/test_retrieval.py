"""FR-02 / FR-07: hybrid retrieval and the access filter that runs before it."""
from __future__ import annotations

from src.core.text import bm25_idf, question_terms
from src.retrieval.access_filter import build_scope
from src.retrieval.hybrid import hybrid_search, reciprocal_rank_fusion
from src.retrieval.keyword_search import get_keyword_index
from src.retrieval.reranker import rerank, score_sentences
from tests.conftest import AUDIT_DOC, HR_DOC, T2, T3


def _search(assistant, question, role):
    scope = build_scope(assistant.registry, role)
    index = get_keyword_index(assistant.registry, scope)
    passages = hybrid_search(question, scope, assistant.registry, assistant.store, assistant.embedder, index, assistant.settings)
    return rerank(question_terms(question), passages, index), index, scope


def test_reciprocal_rank_fusion_rewards_agreement():
    scores = reciprocal_rank_fusion([["a", "b", "c"], ["b", "a", "d"]], k=60)
    assert scores["a"] == scores["b"] > scores["c"] > 0 and scores["c"] == scores["d"]
    assert reciprocal_rank_fusion([["x"], []], k=60)["x"] == 1 / 61


def test_relevant_clause_ranks_first(assistant):
    passages, _, _ = _search(assistant, "When must travel expense claims be submitted?", "employee")
    current = [p for p in passages if p.doc.lifecycle == "current"]
    assert current[0].doc.doc_id == T2 and current[0].chunk.section_number == "4"


def test_similar_wording_from_other_policies_scores_lower(assistant):
    passages, index, _ = _search(assistant, "How many days of paid sick leave do employees get?", "employee")
    top = passages[0]
    assert top.doc.family_id == "leave-policy" and top.chunk.section_title == "Sick Leave"
    sentences = score_sentences("How many days of paid sick leave do employees get?", question_terms("How many days of paid sick leave do employees get?"), passages, index)
    assert "12 days of paid sick leave" in sentences[0].text


def test_search_scope_contains_only_authorised_documents(assistant):
    employee = build_scope(assistant.registry, "employee")
    assert not {HR_DOC, AUDIT_DOC, T3} & set(employee.doc_ids)
    assert HR_DOC in build_scope(assistant.registry, "hr_admin").doc_ids
    assert AUDIT_DOC in build_scope(assistant.registry, "auditor").doc_ids
    assert {HR_DOC, AUDIT_DOC, T3} <= set(build_scope(assistant.registry, "policy_admin").doc_ids)
    assert build_scope(assistant.registry, "nobody").doc_ids == []


def test_restricted_passages_are_never_retrieved_for_an_unauthorised_role(assistant):
    for role, question in [("employee", "How long can an employee be suspended during a misconduct investigation?"),
                           ("employee", "Which expense transactions are tested in full?"),
                           ("auditor", "How long does a final written warning remain on file?")]:
        passages, _, scope = _search(assistant, question, role)
        assert passages, "the public corpus should still return something"
        assert all(scope.can_see(p.doc.doc_id) for p in passages)


def test_keyword_index_statistics_do_not_include_restricted_text(assistant):
    """'vault' only occurs in the audit-restricted policy: for an employee it must look like a word never seen."""
    employee_index = get_keyword_index(assistant.registry, build_scope(assistant.registry, "employee"))
    auditor_index = get_keyword_index(assistant.registry, build_scope(assistant.registry, "auditor"))
    assert employee_index.doc_freq.get("vault", 0) == 0
    assert employee_index.idf("vault") == bm25_idf(len(employee_index.chunks), 0)
    assert auditor_index.doc_freq.get("vault", 0) >= 1
    assert all(chunk.doc_id != AUDIT_DOC for chunk in employee_index.chunks)


def test_vector_store_filter_is_applied_inside_the_query(assistant):
    vector = assistant.embedder.embed(["suspended on full pay during a misconduct investigation"])[0]
    assert assistant.store.query(vector, 5, []) == []
    hits = assistant.store.query(vector, 5, [HR_DOC])
    assert hits and all(chunk_id.startswith(HR_DOC) for chunk_id, _ in hits)
    hits = assistant.store.query(vector, 5, [T2])
    assert hits and all(chunk_id.startswith(T2) for chunk_id, _ in hits)
