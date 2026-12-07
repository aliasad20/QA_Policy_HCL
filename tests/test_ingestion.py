"""Step 5: loading, metadata, chunking, version linking and the ingestion service (FR-01, FR-02, FR-04)."""
from __future__ import annotations

from datetime import date

import pytest

from src.ingestion.chunker import FRONT_MATTER, chunk_by_section, chunk_fixed
from src.ingestion.embedder import HashEmbedder
from src.ingestion.indexer import IngestionService
from src.ingestion.loader import IngestionError, load_document
from src.ingestion.metadata import check_visibility, extract_metadata, parse_date
from src.ingestion.versioning import compute_statuses, requested_versions, version_key
from src.storage.registry import DocumentRecord, Registry
from src.storage.vector_store import InMemoryVectorStore
from tests.conftest import offline_settings


def load(corpus_dir, name):
    return load_document((corpus_dir / name).read_bytes(), name)


# --- loader -------------------------------------------------------------------------------------

def test_pdf_pages_and_running_lines_removed(corpus_dir):
    doc = load(corpus_dir, "travel_policy_v2.pdf")
    assert doc.num_pages == 9 and [p.number for p in doc.pages] == list(range(1, 10))
    body = "\n".join(p.text for p in doc.pages[1:])
    assert "Page 3 of 9" not in body and "Classification: Internal" not in body
    assert "Classification: Internal" in doc.header_text          # still available for metadata


def test_docx_tables_are_extracted_in_reading_order(corpus_dir):
    text = load(corpus_dir, "leave_policy.docx").text
    assert "Annual leave | 20 days per calendar year" in text
    assert text.index("19. Leave Summary") < text.index("Annual leave | 20 days per calendar year")


@pytest.mark.parametrize("name,data,message", [
    ("malware.exe", b"MZ....", "Unsupported file type"),
    ("fake.pdf", b"hello world, not a pdf", "not a PDF"),
    ("fake.docx", b"%PDF-1.7", "not a Word document"),
    ("empty.txt", b"", "empty"),
    ("binary.txt", b"\x00\x01\x02" * 50, "binary data"),
    ("blank.txt", b"   \n\n  ", "No extractable text"),
])
def test_loader_rejects_bad_files(name, data, message):
    with pytest.raises(IngestionError, match=message):
        load_document(data, name)


# --- metadata -----------------------------------------------------------------------------------

@pytest.mark.parametrize("name,version,effective,approval,classification", [
    ("travel_policy_v1.txt", "1.0", "2023-01-01", "approved", "internal"),
    ("travel_policy_v2.pdf", "2.0", "2025-04-01", "approved", "internal"),          # "1 April 2025"
    ("travel_policy_v3_draft.docx", "3.0", "2027-01-01", "draft", "internal"),
    ("information_security_policy.pdf", "4.0", "2025-09-01", "approved", "internal"),  # "September 1, 2025"
    ("leave_policy.docx", "3.0", "2025-01-01", "approved", "internal"),              # "Effective From:"
    ("hr_investigation_procedure.pdf", "1.0", "2025-02-01", "approved", "confidential"),
    ("hybrid_work_guidelines.txt", "2.1", "unknown", "approved", "internal"),        # 01/03/2024 is ambiguous
    ("clean_desk_guidelines.txt", "unknown", "unknown", "unknown", "unknown"),
])
def test_metadata_extraction(corpus_dir, name, version, effective, approval, classification):
    meta, _ = extract_metadata(load(corpus_dir, name))
    assert (meta.version, meta.effective_date, meta.approval, meta.classification) == \
           (version, effective, approval, classification)


def test_unknowns_are_flagged_never_invented(corpus_dir):
    meta, warnings = extract_metadata(load(corpus_dir, "clean_desk_guidelines.txt"))
    assert meta.title == "Clean Desk Guidelines" and meta.family == "clean desk guidelines"
    assert len([w for w in warnings if "stored as unknown" in w]) == 3


def test_travel_versions_share_a_family_and_overrides_win(corpus_dir):
    families = {extract_metadata(load(corpus_dir, n))[0].family
                for n in ("travel_policy_v1.txt", "travel_policy_v2.pdf", "travel_policy_v3_draft.docx")}
    assert families == {"travel policy"}
    meta, _ = extract_metadata(load(corpus_dir, "clean_desk_guidelines.txt"), {"version": "v1.1"})
    assert meta.version == "1.1"


def test_dates():
    assert parse_date("25/03/2024") == ("2024-03-25", None)       # unambiguous day-first
    assert parse_date("01/03/2024")[0] == "unknown"
    assert parse_date("next Tuesday")[0] == "unknown"


def test_visibility_cannot_be_lower_than_classification():
    check_visibility("confidential", "internal")                    # stricter is fine
    with pytest.raises(IngestionError, match="cannot be lower"):
        check_visibility("internal", "confidential")


# --- chunking -------------------------------------------------------------------------------------

@pytest.mark.parametrize("name,last_section", [
    ("travel_policy_v1.txt", "15"), ("travel_policy_v2.pdf", "16"), ("travel_policy_v3_draft.docx", "16"),
])
def test_contents_page_is_not_mistaken_for_sections(corpus_dir, name, last_section):
    chunks = chunk_by_section(load(corpus_dir, name).pages)
    sections = list(dict.fromkeys(c.section for c in chunks if c.section))
    numbered = [s for s in sections if s.isdigit()]
    assert numbered == [str(i) for i in range(1, int(last_section) + 1)]   # each once, in order
    assert sections[-3:] == ["A", "B", "C"]
    assert all("....." not in c.text for c in chunks)


def test_section_4_carries_the_brief_example_with_page(corpus_dir):
    chunks = chunk_by_section(load(corpus_dir, "travel_policy_v2.pdf").pages)
    sec4 = [c for c in chunks if c.section == "4"]
    assert len(sec4) == 1 and sec4[0].section_title == "Expense Claims" and sec4[0].page_start == 4
    assert "Claims must be submitted within 15 days of trip completion." in sec4[0].text
    front = [c for c in chunks if c.section_title == FRONT_MATTER]
    assert front and "Version: 2.0" in front[0].text


def test_wrapped_lines_are_rejoined(corpus_dir):
    text = "\n".join(c.text for c in chunk_by_section(load(corpus_dir, "travel_policy_v1.txt").pages))
    assert ("4.3 Each claim must state the business purpose of the trip and the name of the approver who "
            "authorised it.") in text


def test_chunks_respect_size_limit(corpus_dir, manifest):
    for entry in manifest:
        for c in chunk_by_section(load(corpus_dir, entry["file"]).pages, max_words=180):
            assert c.words <= 190, (entry["file"], c.section, c.words)   # +heading "(continued)" slack


def test_unnumbered_document_uses_plain_headings(corpus_dir):
    chunks = chunk_by_section(load(corpus_dir, "clean_desk_guidelines.txt").pages)
    titles = {c.section_title for c in chunks}
    assert {"At the End of Each Day", "Printing and Copying", "Common Questions"} <= titles
    assert all(c.section is None for c in chunks)


def test_fixed_chunks_ignore_structure(corpus_dir):
    chunks = chunk_fixed(load(corpus_dir, "travel_policy_v2.pdf").pages, size=500, overlap=50)
    assert all(c.words <= 500 for c in chunks) and len(chunks) >= 4
    assert chunks[0].text.split()[450:500] == chunks[1].text.split()[:50]     # 50-token overlap


# --- version linking ------------------------------------------------------------------------------

def _rec(doc_id, version, approval="approved", effective="2024-01-01") -> DocumentRecord:
    return DocumentRecord(doc_id=doc_id, title="P", family="p", version=version, effective_date=effective,
                          approval=approval, status="unknown", visibility="internal", classification="internal",
                          reference="R", owner="O", filename="f", file_path="f", content_hash=doc_id,
                          uploaded_by="u", uploaded_at="t")


def test_version_rules():
    docs = [_rec("v1", "1.0"), _rec("v2", "2"), _rec("v3", "3.0", approval="draft"),
            _rec("v4", "4.0", effective="2030-01-01"), _rec("vx", "unknown")]
    statuses = compute_statuses(docs, today=date(2026, 12, 7))
    assert statuses == {"v1": ("superseded", "v2"), "v2": ("current", None), "v3": ("draft", None),
                        "v4": ("pending", None), "vx": ("unknown", None)}
    assert version_key("2") == version_key("2.0") == version_key("v2.0") and version_key("A") is None
    assert requested_versions("What did version 1 of the travel policy say?") == [(1,)]


# --- ingestion service ----------------------------------------------------------------------------

@pytest.fixture
def service(tmp_path):
    settings = offline_settings(tmp_path)
    return IngestionService(settings, Registry(settings.sqlite_path), InMemoryVectorStore(), HashEmbedder())


def ingest_all(service, corpus_dir, manifest, order=None):
    entries = {e["file"]: e for e in manifest}
    results = {}
    for name in order or entries:
        e = entries[name]
        results[name] = service.ingest((corpus_dir / name).read_bytes(), name, e["visibility"], "admin1", e["owner"])
    return results


def test_ingest_corpus_links_versions(service, corpus_dir, manifest):
    # Upload newest first: status must depend on version and approval, not upload order.
    order = ["travel_policy_v3_draft.docx", "travel_policy_v2.pdf", "travel_policy_v1.txt"]
    order += [e["file"] for e in manifest if e["file"] not in order]
    results = ingest_all(service, corpus_dir, manifest, order)
    doc = {name: service.registry.get_document(r.document.doc_id) for name, r in results.items()}
    assert doc["travel_policy_v2.pdf"].status == "current"
    assert doc["travel_policy_v1.txt"].status == "superseded"
    assert doc["travel_policy_v1.txt"].superseded_by == doc["travel_policy_v2.pdf"].doc_id
    assert doc["travel_policy_v3_draft.docx"].status == "draft"
    assert doc["clean_desk_guidelines.txt"].status == "unknown"
    assert doc["hybrid_work_guidelines.txt"].status == "current"
    assert results["travel_policy_v1.txt"].version_changes == []          # v1 arrived already superseded
    assert results["travel_policy_v2.pdf"].version_changes == []          # only a draft existed before
    assert service.vector_store.count() == sum(r.chunks for r in results.values())


def test_new_version_reports_what_it_superseded(service, corpus_dir, manifest):
    results = ingest_all(service, corpus_dir, manifest, ["travel_policy_v1.txt", "travel_policy_v2.pdf"])
    assert results["travel_policy_v2.pdf"].version_changes == [
        "Travel Policy v1.0: current -> superseded (superseded by Travel Policy v2.0)"]


def test_duplicate_upload_changes_nothing(service, corpus_dir):
    data = (corpus_dir / "code_of_conduct.txt").read_bytes()
    first = service.ingest(data, "code_of_conduct.txt", "public", "admin1")
    second = service.ingest(data, "renamed.txt", "public", "admin1")
    assert second.duplicate and second.document.doc_id == first.document.doc_id
    assert service.vector_store.count() == first.chunks


def test_confidential_document_cannot_be_uploaded_as_internal(service, corpus_dir):
    data = (corpus_dir / "hr_investigation_procedure.pdf").read_bytes()
    with pytest.raises(IngestionError, match="cannot be lower"):
        service.ingest(data, "hr_investigation_procedure.pdf", "internal", "admin1")
    assert service.registry.list_documents() == [] and service.vector_store.count() == 0


def test_index_signature_guards_against_mixed_models(tmp_path, corpus_dir):
    settings = offline_settings(tmp_path)
    registry = Registry(settings.sqlite_path)
    IngestionService(settings, registry, InMemoryVectorStore(), HashEmbedder()).ingest(
        (corpus_dir / "visitor_policy.txt").read_bytes(), "visitor_policy.txt", "public", "admin1")
    other = IngestionService(settings.with_overrides(chunking="fixed"), registry, InMemoryVectorStore(), HashEmbedder())
    with pytest.raises(RuntimeError, match="index was built with"):
        other.check_index_signature()
