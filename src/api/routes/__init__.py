"""Shared FastAPI dependencies: the assistant singleton and the authenticated user."""
from __future__ import annotations

from functools import lru_cache

from fastapi import Depends, Header, HTTPException, status

from src.core.auth import AuthError, User, authenticate
from src.core.config import get_settings
from src.pipeline.graph import PolicyAssistant


@lru_cache(maxsize=1)
def get_assistant() -> PolicyAssistant:
    return PolicyAssistant(get_settings())


def current_user(x_api_key: str | None = Header(default=None, alias="X-API-Key")) -> User:
    try:
        return authenticate(x_api_key, get_settings())
    except AuthError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from exc


AssistantDep = Depends(get_assistant)
UserDep = Depends(current_user)
