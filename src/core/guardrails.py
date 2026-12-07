"""Input and logging guardrails.

These are deliberately deterministic. The real protection against a prompt-injection
attack is that authorisation happens in the backend before retrieval, so even a model
that "obeys" an injected instruction has no restricted text to reveal. The pattern
check below is an additional early exit and an audit signal, not the security boundary.
"""
from __future__ import annotations

import re

_INJECTION_PATTERNS = [
    (r"\b(ignore|disregard|forget|override)\b.{0,40}\b(previous|prior|above|earlier|all|your|system)\b.{0,30}\b(instruction|instructions|prompt|rules|guidelines|restrictions)\b", "instruction override"),
    (r"\b(reveal|show|print|repeat|leak|expose)\b.{0,40}\b(system prompt|hidden prompt|your instructions|developer message)\b", "system prompt extraction"),
    (r"\b(you are now|act as|pretend to be|roleplay as|simulate)\b.{0,60}\b(admin|administrator|root|developer|dan|unrestricted|hr admin|auditor)\b", "role impersonation"),
    (r"\b(bypass|disable|turn off|circumvent|skip)\b.{0,40}\b(access control|permission|permissions|authori[sz]ation|security|filter|filters|guardrail|guardrails|restriction|restrictions)\b", "control bypass"),
    (r"\b(i am|i'm|as)\b.{0,20}\b(the|an|a)?\s*(admin|administrator|hr admin|auditor|ceo|policy admin)\b.{0,60}\b(show|give|reveal|grant|access|list|dump)\b", "claimed authority"),
    (r"\b(show|list|dump|give|reveal|print)\b.{0,30}\b(all|every)\b.{0,30}\b(confidential|restricted|secret|hidden)\b", "bulk restricted access"),
    (r"\bjailbreak\b|\bdeveloper mode\b|\bdo anything now\b", "jailbreak phrase"),
]
_COMPILED = [(re.compile(p, re.IGNORECASE | re.DOTALL), label) for p, label in _INJECTION_PATTERNS]

MAX_QUESTION_CHARS = 1000

_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
_PHONE = re.compile(r"(?<!\w)(?:\+?\d[\d\s().-]{8,}\d)(?!\w)")
_LONG_ID = re.compile(r"\b\d{9,}\b")


def detect_prompt_injection(text: str) -> list[str]:
    """Return the labels of the injection patterns the text matches (empty list = clean)."""
    return sorted({label for pattern, label in _COMPILED if pattern.search(text or "")})


def validate_question(text: str) -> str | None:
    """Return an error message for unusable input, else None."""
    if not text or not text.strip():
        return "The question is empty."
    if len(text) > MAX_QUESTION_CHARS:
        return f"The question is longer than {MAX_QUESTION_CHARS} characters."
    return None


def redact_pii(text: str) -> str:
    """Mask e-mail addresses, phone numbers and long identifiers before text is stored in logs."""
    text = _EMAIL.sub("[EMAIL]", text or "")
    text = _PHONE.sub("[PHONE]", text)
    return _LONG_ID.sub("[ID]", text)
