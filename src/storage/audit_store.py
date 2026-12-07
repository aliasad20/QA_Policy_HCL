"""Audit log and reviewer feedback (FR-08).

What is recorded: the (redacted) question, the ids, versions, content hashes and scores of the
passages that were retrieved, the answer, its citations, the model, the prompt version and the
retrieval settings. Passage *text* is never copied into the log: a reviewer replays an answer by
looking the ids up again, under their own access rights.

The log is append-only (triggers reject UPDATE and DELETE) and hash-chained (each record stores
the hash of the previous one), so any edit to history is detectable with verify_chain().
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from src.storage.db import init_schema, read, transaction, utc_now

SCHEMA = """
CREATE TABLE IF NOT EXISTS audit_log (
    seq            INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id     TEXT NOT NULL UNIQUE,
    kind           TEXT NOT NULL CHECK (kind IN ('ask', 'compare')),
    created_at     TEXT NOT NULL,
    user_id        TEXT NOT NULL,
    role           TEXT NOT NULL,
    question       TEXT NOT NULL,       -- personal identifiers redacted
    status         TEXT NOT NULL,
    answer         TEXT,
    retrieved      TEXT NOT NULL,       -- JSON: [{chunk_id, doc_id, version, content_hash, score, rank}]
    citations      TEXT NOT NULL,       -- JSON: [chunk_id]
    warnings       TEXT NOT NULL,       -- JSON: [str]
    max_visibility TEXT NOT NULL,       -- highest visibility among recorded passages; gates who may read it
    model          TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    config         TEXT NOT NULL,       -- JSON snapshot of retrieval settings
    latency_ms     INTEGER NOT NULL,
    prev_hash      TEXT NOT NULL,
    record_hash    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_log (created_at);

CREATE TRIGGER IF NOT EXISTS audit_log_no_update BEFORE UPDATE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_log_no_delete BEFORE DELETE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;

CREATE TABLE IF NOT EXISTS feedback (
    feedback_id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id  TEXT NOT NULL REFERENCES audit_log (request_id),
    user_id     TEXT NOT NULL,
    role        TEXT NOT NULL,
    rating      TEXT NOT NULL CHECK (rating IN ('correct', 'wrong_answer', 'wrong_citation', 'unsupported')),
    comment     TEXT,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_feedback_request ON feedback (request_id);
"""

GENESIS = "0" * 64
VISIBILITY_ORDER = ("public", "internal", "restricted", "confidential")


@dataclass
class AuditEntry:
    request_id: str
    kind: str
    user_id: str
    role: str
    question: str
    status: str
    answer: str | None
    retrieved: list[dict]
    citations: list[str]
    warnings: list[str]
    max_visibility: str
    model: str
    prompt_version: str
    config: dict
    latency_ms: int
    created_at: str = field(default_factory=utc_now)


_JSON_FIELDS = ("retrieved", "citations", "warnings", "config")


def _canonical(entry: dict) -> str:
    return json.dumps(entry, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _hash(prev_hash: str, entry: dict) -> str:
    return hashlib.sha256((prev_hash + _canonical(entry)).encode()).hexdigest()


def _row_to_dict(row) -> dict:
    data = dict(row)
    for key in _JSON_FIELDS:
        data[key] = json.loads(data[key])
    return data


def max_visibility(levels: Iterable[str]) -> str:
    present = set(levels)
    for level in reversed(VISIBILITY_ORDER):
        if level in present:
            return level
    return "public"


class AuditStore:
    def __init__(self, path: Path):
        self.path = path
        init_schema(path, SCHEMA)

    def record(self, entry: AuditEntry) -> str:
        """Append one record; returns its hash. The write lock is taken before reading the
        previous hash so two writers cannot fork the chain."""
        data = asdict(entry)
        with transaction(self.path, immediate=True) as conn:
            row = conn.execute("SELECT record_hash FROM audit_log ORDER BY seq DESC LIMIT 1").fetchone()
            prev_hash = row["record_hash"] if row else GENESIS
            record_hash = _hash(prev_hash, data)
            stored = {k: json.dumps(v) if k in _JSON_FIELDS else v for k, v in data.items()}
            stored.update(prev_hash=prev_hash, record_hash=record_hash)
            cols = list(stored)
            conn.execute(f"INSERT INTO audit_log ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                         [stored[c] for c in cols])
        return record_hash

    def get(self, request_id: str) -> dict | None:
        with read(self.path) as conn:
            row = conn.execute("SELECT * FROM audit_log WHERE request_id = ?", (request_id,)).fetchone()
        return _row_to_dict(row) if row else None

    def list_recent(self, levels: Iterable[str], limit: int = 50) -> list[dict]:
        """Recent records whose passages the caller is cleared to see."""
        levels = list(levels)
        if not levels:
            return []
        with read(self.path) as conn:
            rows = conn.execute(
                f"SELECT * FROM audit_log WHERE max_visibility IN ({','.join('?' * len(levels))}) "
                "ORDER BY seq DESC LIMIT ?", [*levels, limit]).fetchall()
        return [_row_to_dict(r) for r in rows]

    def verify_chain(self) -> tuple[bool, int, str | None]:
        """Recompute every hash. Returns (ok, records checked, first bad request_id)."""
        prev = GENESIS
        count = 0
        with read(self.path) as conn:
            for row in conn.execute("SELECT * FROM audit_log ORDER BY seq"):
                data = _row_to_dict(row)
                stored_prev, stored_hash = data.pop("prev_hash"), data.pop("record_hash")
                data.pop("seq")
                if stored_prev != prev or _hash(prev, data) != stored_hash:
                    return False, count, data["request_id"]
                prev = stored_hash
                count += 1
        return True, count, None

    # --- feedback ---------------------------------------------------------------------------
    def add_feedback(self, request_id: str, user_id: str, role: str, rating: str, comment: str | None) -> int:
        with transaction(self.path) as conn:
            cur = conn.execute(
                "INSERT INTO feedback (request_id, user_id, role, rating, comment, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)", (request_id, user_id, role, rating, comment, utc_now()))
            return int(cur.lastrowid)

    def feedback_for(self, request_id: str) -> list[dict]:
        with read(self.path) as conn:
            rows = conn.execute("SELECT * FROM feedback WHERE request_id = ? ORDER BY feedback_id",
                                (request_id,)).fetchall()
        return [dict(r) for r in rows]

    def negative_feedback(self) -> list[dict]:
        """Reviewed failures, joined with their audit record: candidates for the evaluation set."""
        with read(self.path) as conn:
            rows = conn.execute(
                "SELECT f.*, a.kind, a.question, a.status AS response_status, a.answer, a.citations "
                "FROM feedback f JOIN audit_log a USING (request_id) "
                "WHERE f.rating != 'correct' ORDER BY f.feedback_id").fetchall()
        out = []
        for r in rows:
            item = dict(r)
            item["citations"] = json.loads(item["citations"])
            out.append(item)
        return out
