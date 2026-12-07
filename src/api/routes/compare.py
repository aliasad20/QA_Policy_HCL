from __future__ import annotations

from fastapi import APIRouter

from src.api.routes import AssistantDep, UserDep
from src.core.auth import User
from src.pipeline.graph import PolicyAssistant
from src.schemas.query import CompareRequest
from src.schemas.response import AnswerResponse

router = APIRouter(tags=["comparison"])


@router.post("/compare", response_model=AnswerResponse, summary="Compare two documents, versions or excerpts (FR-05)")
def compare(request: CompareRequest, user: User = UserDep, assistant: PolicyAssistant = AssistantDep) -> AnswerResponse:
    """Clause-level comparison. Every reported difference carries the text and a citation for both sides.
    A document the caller cannot see is treated exactly like a document that does not exist."""
    return assistant.compare(request, user)
