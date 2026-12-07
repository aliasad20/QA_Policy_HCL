from __future__ import annotations

import hashlib
import re
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, UploadFile, status

from src.api.routes import AssistantDep, UserDep
from src.core.access_control import VISIBILITY_LABELS, allowed_visibilities, can_upload, can_view
from src.core.auth import User
from src.ingestion.loader import SUPPORTED_EXTENSIONS, UnsupportedDocument
from src.pipeline.graph import PolicyAssistant
from src.schemas.document import DocumentOut, IngestResult

router = APIRouter(tags=["documents"])
MAX_UPLOAD_BYTES = 20 * 1024 * 1024


def _safe_name(filename: str) -> str:
    name = Path(filename or "upload").name
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name).lstrip(".") or "upload"


@router.get("/documents", response_model=list[DocumentOut], summary="List the documents visible to the caller")
def list_documents(user: User = UserDep, assistant: PolicyAssistant = AssistantDep) -> list[DocumentOut]:
    documents = assistant.registry.list_documents(allowed_visibilities(user.role))
    return [DocumentOut(**d.model_dump(include=set(DocumentOut.model_fields))) for d in documents]


@router.post("/documents", response_model=IngestResult, summary="Upload and index a policy document (FR-01, FR-02)")
async def upload_document(
    file: UploadFile = File(...),
    visibility: str = Form(..., description=f"One of: {', '.join(VISIBILITY_LABELS)}"),
    title: str | None = Form(None),
    family_id: str | None = Form(None, description="Groups versions of the same policy"),
    version: str | None = Form(None),
    effective_date: str | None = Form(None),
    approval_status: str | None = Form(None, description="approved | draft | superseded"),
    supersedes: str | None = Form(None),
    owner: str | None = Form(None),
    doc_type: str = Form("policy"),
    user: User = UserDep,
    assistant: PolicyAssistant = AssistantDep,
) -> IngestResult:
    """Only policy admins may upload. Fields left empty are read from the document; anything
    still missing is stored as 'unknown' and flagged, never guessed."""
    if not can_upload(user.role):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only policy admins can upload documents")
    name = _safe_name(file.filename or "")
    if Path(name).suffix.lower() not in SUPPORTED_EXTENSIONS:
        raise HTTPException(status_code=415, detail=f"Unsupported file type. Supported: {sorted(SUPPORTED_EXTENSIONS)}")
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="The uploaded file is empty")
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File larger than 20 MB")

    upload_dir = assistant.settings.policy_dir / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    target = upload_dir / name
    if target.exists() and target.read_bytes() != data:
        target = upload_dir / f"{target.stem}_{hashlib.sha256(data).hexdigest()[:8]}{target.suffix}"
    target.write_bytes(data)

    admin_metadata = {"visibility": visibility, "title": title, "family_id": family_id, "version": version,
                      "effective_date": effective_date, "status": approval_status, "supersedes": supersedes,
                      "owner": owner, "doc_type": doc_type, "source": "uploaded"}
    try:
        return assistant.indexer.ingest_file(target, admin_metadata, ingested_by=user.user_id)
    except (UnsupportedDocument, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/documents/{doc_id}/chunks/{chunk_id}", summary="Open the passage behind a citation")
def get_passage(doc_id: str, chunk_id: str, user: User = UserDep, assistant: PolicyAssistant = AssistantDep) -> dict:
    document = assistant.registry.get_document(doc_id)
    chunk = assistant.registry.get_chunk(chunk_id)
    # Same response for "does not exist" and "not visible to you": existence is not disclosed.
    if document is None or chunk is None or chunk.doc_id != doc_id or not can_view(user.role, document.visibility):
        raise HTTPException(status_code=404, detail="Passage not found")
    return {"doc_id": doc_id, "chunk_id": chunk_id, "title": document.title, "version": document.version,
            "effective_date": document.effective_date, "status": document.status, "lifecycle": document.lifecycle,
            "section": chunk.section_label, "page_start": chunk.page_start, "page_end": chunk.page_end,
            "text": chunk.text, "content_hash": chunk.content_hash, "source_file": document.source_file}
