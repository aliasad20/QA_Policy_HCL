from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Query

from src.api.routes import AssistantDep, UserDep
from src.core.access_control import can_review
from src.core.auth import User
from src.pipeline.graph import PolicyAssistant

router = APIRouter(tags=["feedback and audit"])


@router.get("/audit", summary="List audit records (FR-08)")
def list_audit(limit: int = Query(50, ge=1, le=500), user: User = UserDep, assistant: PolicyAssistant = AssistantDep) -> list[dict]:
    """Reviewers see every request; other users see their own. Questions that rest on evidence
    outside the viewer's clearance are redacted."""
    own_only = None if can_review(user.role) else user.user_id
    return assistant.audit.list(user.role, limit=limit, user_id=own_only)


@router.get("/audit/{request_id}", summary="Full audit record: question, retrieved passages, answer, citations, feedback")
def get_audit(request_id: str, user: User = UserDep, assistant: PolicyAssistant = AssistantDep) -> dict:
    raw = assistant.audit.get_raw(request_id)
    if raw is None or not (can_review(user.role) or raw["user_id"] == user.user_id):
        raise HTTPException(status_code=404, detail="Request not found")
    return assistant.audit.get(request_id, user.role)


@router.get("/evaluation/latest", summary="Headline metrics of the last evaluation run (FR-09)")
def latest_evaluation(user: User = UserDep, assistant: PolicyAssistant = AssistantDep) -> dict:
    """Summary only. Per-case answers stay on disk because some test cases exercise restricted documents."""
    path = assistant.settings.base_dir / "evaluation" / "reports" / "eval_report.json"
    if not path.exists():
        raise HTTPException(status_code=404, detail="No evaluation report yet. Run: python -m evaluation.runner")
    report = json.loads(path.read_text(encoding="utf-8"))
    return {"generated_at": report["generated_at"], "configuration": report["configuration"], "summary": report["summary"],
            "threshold_sweep": report.get("threshold_sweep", [])}
