from __future__ import annotations

from fastapi import APIRouter, HTTPException

from src.api.routes import AssistantDep, UserDep
from src.core.access_control import can_review, can_view_all
from src.core.auth import User
from src.pipeline.graph import PolicyAssistant
from src.schemas.feedback import FeedbackOut, FeedbackRequest

router = APIRouter(tags=["feedback and audit"])


@router.post("/feedback", response_model=FeedbackOut, summary="Record reviewer feedback on an answer (FR-08)")
def submit_feedback(request: FeedbackRequest, user: User = UserDep, assistant: PolicyAssistant = AssistantDep) -> FeedbackOut:
    """A user can rate their own answers; reviewers (auditor, policy admin) can rate any answer whose
    evidence they are cleared to see."""
    record = assistant.audit.get_raw(request.request_id)
    is_owner = record is not None and record["user_id"] == user.user_id
    if record is None or not (is_owner or can_review(user.role)):
        raise HTTPException(status_code=404, detail="Request not found")
    if not can_view_all(user.role, record["visibilities"]):
        raise HTTPException(status_code=403, detail="This answer rests on evidence you are not cleared to review")
    saved = assistant.audit.add_feedback(request.request_id, user.user_id, user.role, request.rating,
                                         request.comment, request.corrected_answer)
    return FeedbackOut(**saved)
