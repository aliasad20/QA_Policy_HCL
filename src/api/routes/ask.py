from __future__ import annotations

from fastapi import APIRouter

from src.api.routes import AssistantDep, UserDep
from src.core.auth import User
from src.pipeline.graph import PolicyAssistant
from src.schemas.query import AskRequest
from src.schemas.response import AnswerResponse

router = APIRouter(tags=["question answering"])


@router.post("/ask", response_model=AnswerResponse, summary="Ask a policy question (FR-03, FR-04, FR-06)")
def ask(request: AskRequest, user: User = UserDep, assistant: PolicyAssistant = AssistantDep) -> AnswerResponse:
    """Answer from authorised, retrieved passages only. Returns citations, version flags and,
    when the evidence is missing, weak or contradictory, an abstention that says why."""
    return assistant.ask(request.question, user)
