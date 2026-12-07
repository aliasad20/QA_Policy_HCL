"""Step 4: SQLite registry, audit store and vector index."""
from __future__ import annotations

import sqlite3

import numpy as np
import pytest

from src.storage.audit_store import AuditEntry, AuditStore, max_visibility
from src.storage.registry import ChunkRecord, DocumentRecord, Registry
from src.storage.vector_store import ChromaVectorStore, InMemoryVectorStore

EMPLOYEE_LEVELS = ["public", "internal"]


def _doc(doc_id: str, visibility: str, family: str = "travel policy", version: str = "1.0") -> DocumentRecord:
    return DocumentRecord(
        doc_id=doc_id, title=family.title(), family=family, version=version, effective_date="2025-01-01",
        approval="approved", status="current", visibility=visibility, classification=visibility.title(),
        reference="REF-1", owner="Owner", filename=f"{doc_id}.txt", file_path=f"/x/{doc_id}.txt",
        content_hash=f"hash-{doc_id}", uploaded_by="admin1", uploaded_at="2026-01-01T00:00:00Z",
        warnings=["effective date unknown"] if visibility == "public" else [],
    )


def _chunks(doc_id: str, visibility: str, n: int = 2) -> list[ChunkRecord]:
    return [ChunkRecord(chunk_id=f"{doc_id}#{i:03d}", doc_id=doc_id, ord=i, text=f"text {doc_id} {i}",
                        visibility=visibility, section=str(i + 1), section_title="T", page_start=1, page_end=1)
            for i in range(n)]


@pytest.fixture
def registry(tmp_path) -> Registry:
    reg = Registry(tmp_path / "t.sqlite")
    reg.add_document(_doc("d_internal", "internal"), _chunks("d_internal", "internal"))
    reg.add_document(_doc("d_secret", "confidential", family="hr procedure"), _chunks("d_secret", "confidential"))
    return reg


def test_registry_roundtrip_and_counts(registry):
    doc = registry.get_document("d_internal")
    assert doc.num_chunks == 2 and doc.label == "Travel Policy v1.0"
    assert registry.find_by_hash("hash-d_secret").doc_id == "d_secret"
    assert [c.chunk_id for c in registry.chunks_for_doc("d_internal")] == ["d_internal#000", "d_internal#001"]


def test_visibility_filter_is_applied_in_sql(registry):
    visible = registry.chunks_visible_to(EMPLOYEE_LEVELS)
    assert {c.doc_id for c in visible} == {"d_internal"}
    assert {d.doc_id for d in registry.list_documents(EMPLOYEE_LEVELS)} == {"d_internal"}
    assert registry.chunks_visible_to([]) == []


def test_status_update_bumps_revision_and_delete_cascades(registry):
    before = registry.revision()
    registry.set_statuses({"d_internal": ("superseded", "d_new")})
    assert registry.get_document("d_internal").status == "superseded"
    assert registry.get_document("d_internal").superseded_by == "d_new"
    assert registry.revision() == before + 1
    registry.delete_document("d_internal")
    assert registry.get_document("d_internal") is None
    assert registry.get_chunks(["d_internal#000"]) == {}


def test_duplicate_content_hash_rejected(registry):
    clone = _doc("d_clone", "internal")
    clone.content_hash = "hash-d_internal"
    with pytest.raises(sqlite3.IntegrityError):
        registry.add_document(clone, [])


# --- audit ------------------------------------------------------------------------------------

def _entry(rid: str, vis: str = "internal") -> AuditEntry:
    return AuditEntry(request_id=rid, kind="ask", user_id="u1", role="employee", question="q [email]",
                      status="answered", answer="a", retrieved=[{"chunk_id": "c1", "score": 0.9}],
                      citations=["c1"], warnings=[], max_visibility=vis, model="m", prompt_version="qa-v1",
                      config={"top_k": 5}, latency_ms=12)


@pytest.fixture
def audit(tmp_path) -> AuditStore:
    store = AuditStore(tmp_path / "t.sqlite")
    for i in range(3):
        store.record(_entry(f"r{i}", vis="confidential" if i == 2 else "internal"))
    return store


def test_audit_roundtrip_and_visibility_gate(audit):
    rec = audit.get("r0")
    assert rec["retrieved"][0]["chunk_id"] == "c1" and rec["config"]["top_k"] == 5
    assert {r["request_id"] for r in audit.list_recent(EMPLOYEE_LEVELS)} == {"r0", "r1"}
    assert max_visibility(["internal", "confidential", "public"]) == "confidential"


def test_audit_log_is_append_only(audit):
    with sqlite3.connect(audit.path) as conn, pytest.raises(sqlite3.DatabaseError, match="append-only"):
        conn.execute("UPDATE audit_log SET answer = 'edited' WHERE request_id = 'r0'")
    with sqlite3.connect(audit.path) as conn, pytest.raises(sqlite3.DatabaseError, match="append-only"):
        conn.execute("DELETE FROM audit_log WHERE request_id = 'r0'")


def test_hash_chain_detects_tampering(audit):
    assert audit.verify_chain() == (True, 3, None)
    # An attacker with raw database access drops the trigger and edits a record.
    with sqlite3.connect(audit.path) as conn:
        conn.execute("DROP TRIGGER audit_log_no_update")
        conn.execute("UPDATE audit_log SET answer = 'edited' WHERE request_id = 'r1'")
    ok, _, bad = audit.verify_chain()
    assert not ok and bad == "r1"


def test_feedback_joins_audit(audit):
    audit.add_feedback("r0", "rev1", "reviewer", "wrong_citation", "cites the wrong section")
    audit.add_feedback("r1", "rev1", "reviewer", "correct", None)
    failures = audit.negative_feedback()
    assert [f["request_id"] for f in failures] == ["r0"] and failures[0]["citations"] == ["c1"]


# --- vector index -----------------------------------------------------------------------------

@pytest.fixture(params=["memory", "chroma"])
def store(request, tmp_path):
    s = InMemoryVectorStore() if request.param == "memory" else ChromaVectorStore(tmp_path / "chroma")
    rng = np.random.default_rng(0)
    vecs = rng.normal(size=(4, 384)).astype(np.float32)
    vecs /= np.linalg.norm(vecs, axis=1, keepdims=True)
    s.add(["pub#0", "pub#1"], vecs[:2], doc_id="pub", visibility="internal")
    s.add(["sec#0", "sec#1"], vecs[2:], doc_id="sec", visibility="confidential")
    s.vecs = vecs
    return s


def test_vector_query_respects_visibility(store):
    # Query with the confidential vector itself: an unfiltered search would rank it first.
    hits = store.query(store.vecs[2], k=4, levels=EMPLOYEE_LEVELS)
    assert {h.chunk_id for h in hits} == {"pub#0", "pub#1"}
    admin_hits = store.query(store.vecs[2], k=1, levels=["internal", "confidential"])
    assert admin_hits[0].chunk_id == "sec#0" and admin_hits[0].score == pytest.approx(1.0, abs=1e-4)


def test_vector_query_doc_filter_and_delete(store):
    hits = store.query(store.vecs[0], k=4, levels=["internal", "confidential"], doc_ids=["sec"])
    assert {h.chunk_id for h in hits} == {"sec#0", "sec#1"}
    assert store.query(store.vecs[0], k=4, levels=[]) == []
    store.delete_doc("pub")
    assert store.count() == 2
