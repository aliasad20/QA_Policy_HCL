"""FR-01 / FR-02 / FR-04: loading, metadata, chunking, version linking."""
from __future__ import annotations

from datetime import date

import pytest

from src.core.access_control import UNCLASSIFIED
from src.ingestion.chunker import chunk_document
from src.ingestion.indexer import EmbedderMismatch, Indexer, load_manifest
from src.ingestion.loader import UnsupportedDocument, load_document, merge_wrapped_lines
from src.ingestion.metadata import extract_metadata, parse_date, version_key
from src.ingestion.versioning import resolve_family
from src.schemas.document import DocumentMetadata
from tests.conftest import T1, T2, T3


@pytest.mark.parametrize("name, sentence", [
    ("synthetic/travel_expense_policy_v1.0.txt", "4.1 Claims must be submitted within 30 days of trip completion."),
    ("synthetic/travel_expense_policy_v2.0.pdf", "4.1 Claims must be submitted within 15 days of trip completion."),
    ("synthetic/travel_expense_policy_v3.0_draft.docx", "4.1 Claims must be submitted within 10 days of trip completion."),
])
def test_all_three_formats_load_with_clauses_intact(policy_dir, name, sentence):
    loaded = load_document(policy_dir / name)
    assert sentence in [line for _, line in loaded.lines]


def test_pdf_keeps_page_numbers_and_drops_page_footer(policy_dir):
    loaded = load_document(policy_dir / "synthetic/travel_expense_policy_v2.0.pdf")
    assert [page for page, _ in loaded.pages] == [1, 2]
    assert not any("Page 1 of" in line for _, line in loaded.lines)


def test_hard_wrapped_text_is_rejoined_but_headings_are_not():
    long_line = "4.4 Claims submitted after the deadline are not reimbursed unless the Finance Controller"
    lines = merge_wrapped_lines(["4. Expense Claims", long_line, "accepts the late claim in writing.", "", "Version: 2.0", "Status: Approved"])
    assert lines == ["4. Expense Claims", f"{long_line} accepts the late claim in writing.", "Version: 2.0", "Status: Approved"]


def test_docx_table_rows_are_extracted(policy_dir):
    loaded = load_document(policy_dir / "synthetic/hr_disciplinary_investigation_procedure_v1.0.docx")
    assert "Final written warning | Repeated or serious misconduct | 12 months" in loaded.text


def test_unsupported_and_empty_files_are_rejected(tmp_path):
    bad = tmp_path / "policy.xlsx"
    bad.write_bytes(b"x")
    with pytest.raises(UnsupportedDocument):
        load_document(bad)
    empty = tmp_path / "empty.txt"
    empty.write_text("   \n")
    with pytest.raises(UnsupportedDocument):
        load_document(empty)


def test_metadata_is_read_from_the_document(policy_dir):
    manifest = load_manifest(policy_dir)
    name = "synthetic/travel_expense_policy_v2.0.pdf"
    meta = extract_metadata(load_document(policy_dir / name), manifest[name])
    assert (meta.title, meta.version, meta.effective_date, meta.status) == ("Travel and Expense Policy", "2.0", "2026-10-01", "approved")
    assert meta.owner == "Finance Controller"
    assert meta.supersedes == "Travel and Expense Policy v1.0"
    assert meta.doc_id == T2 and meta.visibility == "internal"
    assert meta.provenance["version"] == "document" and meta.provenance["visibility"] == "admin"


def test_missing_metadata_is_unknown_never_guessed(policy_dir):
    manifest = load_manifest(policy_dir)
    name = "synthetic/international_travel_claims_guidance_note.txt"
    meta = extract_metadata(load_document(policy_dir / name), manifest[name])
    assert (meta.version, meta.effective_date, meta.status, meta.owner) == ("unknown",) * 4
    assert meta.title == "Guidance Note: International Travel Claims"
    assert len([w for w in meta.warnings if "not stated" in w]) == 3


def test_unparseable_effective_date_is_flagged(policy_dir):
    meta = extract_metadata(load_document(policy_dir / "synthetic/travel_expense_policy_v3.0_draft.docx"), {"visibility": "draft_restricted"})
    assert meta.effective_date == "unknown" and meta.status == "draft"
    assert any("To be confirmed" in w for w in meta.warnings)


def test_date_parsing_refuses_ambiguous_dates():
    assert parse_date("1 October 2026")[0] == "2026-10-01"
    assert parse_date("January 1, 2025")[0] == "2025-01-01"
    assert parse_date("25/12/2026")[0] == "2026-12-25"
    value, warning = parse_date("03/04/2026")
    assert value == "unknown" and "ambiguous" in warning


def test_document_without_visibility_label_fails_closed(tmp_path):
    path = tmp_path / "memo.txt"
    path.write_text("Title: Canteen Memo\nVersion: 1.0\n\n1. Hours\n1.1 The canteen opens at 08:00 every working day.\n")
    meta = extract_metadata(load_document(path))
    assert meta.visibility == UNCLASSIFIED


def test_admin_metadata_overrides_document_and_is_flagged(tmp_path):
    path = tmp_path / "memo.txt"
    path.write_text("Title: Canteen Memo\nVersion: 1.0\nStatus: Approved\nClassification: Internal\n\n1. Hours\n1.1 The canteen opens at 08:00.\n")
    meta = extract_metadata(load_document(path), {"visibility": "hr_confidential", "status": "draft"})
    assert meta.visibility == "hr_confidential" and meta.status == "draft"
    assert any("visibility" in w for w in meta.warnings) and any("status" in w for w in meta.warnings)


def test_chunks_follow_sections_and_keep_citation_metadata(policy_dir):
    loaded = load_document(policy_dir / "synthetic/travel_expense_policy_v2.0.pdf")
    chunks = chunk_document(loaded, T2)
    section4 = next(c for c in chunks if c.section_number == "4")
    assert section4.section_title == "Expense Claims" and section4.clause_range == "4.1-4.4" and section4.page_start == 1
    assert all(f"4.{i} " in section4.text for i in (1, 2, 3, 4))
    assert "5.1" not in section4.text and "3.4" not in section4.text          # no bleed between sections
    assert [c.section_number for c in chunks][:4] == ["", "1", "2", "3"]       # header block, then the numbered sections


def test_long_section_is_split_on_clause_boundaries_with_overlap(tmp_path):
    clauses = [f"2.{i} Clause number {i} " + "requires a documented control and a named owner. " * 6 for i in range(1, 13)]
    path = tmp_path / "long.txt"
    path.write_text("Title: Long Policy\nVersion: 1.0\n\n2. Controls\n" + "\n".join(clauses) + "\n")
    chunks = [c for c in chunk_document(load_document(path), "long", max_words=150, overlap_words=60) if c.section_number == "2"]
    assert len(chunks) > 1 and all(c.n_words <= 150 + 60 for c in chunks)
    for chunk in chunks:                                                      # every clause is whole
        assert all(line.endswith("owner.") for line in chunk.text.splitlines())
    assert chunks[0].text.splitlines()[-1] == chunks[1].text.splitlines()[0]  # one clause of overlap


def _doc(version, status, effective, supersedes=""):
    return DocumentMetadata(doc_id=f"p-v{version}", family_id="p", title="P", version=version, status=status,
                            effective_date=effective, supersedes=supersedes, visibility="internal",
                            source_file="p.txt", file_type="txt", content_hash=version)


def test_version_resolution_prefers_approved_effective_not_newest():
    family = resolve_family([_doc("1.0", "approved", "2024-04-01"), _doc("2.0", "approved", "2026-10-01", "P v1.0"),
                             _doc("3.0", "draft", "unknown", "P v2.0")], today=date(2026, 12, 7))
    assert {d.version: d.lifecycle for d in family} == {"1.0": "superseded", "2.0": "current", "3.0": "draft"}
    assert next(d for d in family if d.version == "1.0").superseded_by == "p-v2.0"


def test_approved_but_future_dated_version_is_not_current_yet():
    family = resolve_family([_doc("1.0", "approved", "2024-04-01"), _doc("2.0", "approved", "2027-01-01", "P v1.0")], today=date(2026, 12, 7))
    assert {d.version: d.lifecycle for d in family} == {"1.0": "current", "2.0": "not_yet_effective"}


def test_two_approved_versions_without_link_are_resolved_by_date_and_flagged():
    family = resolve_family([_doc("1.0", "approved", "2024-04-01"), _doc("2.0", "approved", "2026-10-01")], today=date(2026, 12, 7))
    current = next(d for d in family if d.lifecycle == "current")
    assert current.version == "2.0" and any("inferred" in w for w in current.warnings)


def test_two_approved_versions_that_cannot_be_ordered_are_a_conflict():
    family = resolve_family([_doc("2.0", "approved", "unknown"), _doc("2.1", "approved", "unknown")], today=date(2026, 12, 7))
    assert {d.lifecycle for d in family} == {"conflict"}


def test_version_keys_compare_numerically():
    assert version_key("2") == version_key("2.0") and version_key("1.10") > version_key("1.9") and version_key("unknown") is None


def test_corpus_lifecycle_after_ingestion(assistant):
    lifecycle = {d.doc_id: d.lifecycle for d in assistant.registry.list_documents()}
    assert (lifecycle[T1], lifecycle[T2], lifecycle[T3]) == ("superseded", "current", "draft")
    guidance = next(d for d in assistant.registry.list_documents() if d.family_id == "international-travel-claims-guidance")
    assert guidance.lifecycle == "unknown"


def test_reingesting_an_identical_file_is_skipped(assistant, policy_dir):
    before = assistant.registry.counts()
    result = assistant.indexer.ingest_file(policy_dir / "synthetic/leave_policy_v3.1.docx", {"visibility": "internal", "family_id": "leave-policy"})
    assert result.skipped and assistant.registry.counts() == before


def test_index_refuses_a_different_embedder(assistant, settings):
    class OtherEmbedder:
        name, is_semantic = "some-other-model", True

        def embed(self, texts):
            return [[0.0] * 768 for _ in texts]

    with pytest.raises(EmbedderMismatch):
        Indexer(settings, assistant.registry, assistant.store, OtherEmbedder()).check_embedder()
