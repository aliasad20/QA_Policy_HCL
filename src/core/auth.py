"""API-key authentication for the prototype.

Authentication answers "who is calling"; `access_control` answers "what may they see".
The key table comes from POLICY_API_KEYS so no credential is hard-wired into the code
path, and unknown keys are rejected.
"""
from __future__ import annotations

from dataclasses import dataclass

from src.core.access_control import ROLES
from src.core.config import Settings, get_settings


@dataclass(frozen=True)
class User:
    user_id: str
    role: str


class AuthError(Exception):
    pass


def parse_api_keys(raw: str) -> dict[str, User]:
    table: dict[str, User] = {}
    for item in raw.split(","):
        parts = [p.strip() for p in item.split(":")]
        if len(parts) != 3 or not all(parts):
            continue
        key, user_id, role = parts
        if role in ROLES:
            table[key] = User(user_id=user_id, role=role)
    return table


def authenticate(api_key: str | None, settings: Settings | None = None) -> User:
    settings = settings or get_settings()
    user = parse_api_keys(settings.api_keys).get(api_key or "")
    if user is None:
        raise AuthError("Missing or invalid API key")
    return user
