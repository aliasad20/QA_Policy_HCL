"""Audit and feedback store (FR-08).

Each request is recorded with the question, the retrieved passages, the answer, its
citations and the versions of the index / embedder / composer that produced it, so a
reviewer can reproduce the answer from recorded sources.

Privacy rules:
* the stored question is PII-redacted;
* a record remembers the visibility labels of every passage it contains, and
  `get()` redacts the passage text and the answer for any viewer whose role is not
  cleared for all of those labels (FR-07: no leakage through logs).
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from src.core.access_control import can_view_all
from src.core.guardrails import redact_pii

REDACTED = "[REDACTED: restricted evidence, not visible to your role]"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS audit_log (
    request_id    TEXT PRIMARY KEY,
    created_at    TEXT NOT NULL,
    user_id       TEXT NOT NULL,
    role          TEXT NOT NULL,
    mode          TEXT NOT NULL,
    status        TEXT NOT NULL,
    question      TEXT NOT NULL,
    visibilities  TEXT NOT NULL,
    response_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS feedback (
    feedback_id      INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id       TEXT NOT NULL REFERENCES audit_log(request_id),
    reviewer_id      TEXT NOT NULL,
    reviewer_role    TEXT NOT NULL,
    rating           TEXT NOT NULL,
    comment          TEXT NOT NULL,
    corrected_answer TEXT NOT NULL,
    created_at       TEXT NOT NULL
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class AuditStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as conn:
            conn.executescript(_SCHEMA)

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=15)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    # ------------------------------------------------------------------ write
    def record(self, response: dict, user_id: str, role: str, visibilities: list[str]) -> None:
        stored = dict(response)
        stored["question"] = redact_pii(stored.get("question", ""))
        with self._conn() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO audit_log(request_id, created_at, user_id, role, mode, status, question, "
                "visibilities, response_json) VALUES(?,?,?,?,?,?,?,?,?)",
                (stored["request_id"], _now(), user_id, role, stored.get("mode", "qa"), stored["status"],
                 stored["question"], json.dumps(sorted(set(visibilities))), json.dumps(stored)),
            )

    def add_feedback(self, request_id: str, reviewer_id: str, reviewer_role: str, rating: str,
                     comment: str = "", corrected_answer: str = "") -> dict:
        created = _now()
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO feedback(request_id, reviewer_id, reviewer_role, rating, comment, corrected_answer, created_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (request_id, reviewer_id, reviewer_role, rating, redact_pii(comment), corrected_answer, created),
            )
            feedback_id = cur.lastrowid
        return {"feedback_id": feedback_id, "request_id": request_id, "reviewer_id": reviewer_id,
                "reviewer_role": reviewer_role, "rating": rating, "comment": redact_pii(comment),
                "corrected_answer": corrected_answer, "created_at": created}

    # ------------------------------------------------------------------ read
    def _feedback_for(self, conn: sqlite3.Connection, request_id: str) -> list[dict]:
        rows = conn.execute("SELECT * FROM feedback WHERE request_id = ? ORDER BY feedback_id", (request_id,)).fetchall()
        return [dict(r) for r in rows]

    def get_raw(self, request_id: str) -> dict | None:
        """Unredacted record for internal permission checks. Never return this to a caller."""
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM audit_log WHERE request_id = ?", (request_id,)).fetchone()
            if row is None:
                return None
            record = dict(row)
            record["visibilities"] = json.loads(record["visibilities"])
            record["response"] = json.loads(record.pop("response_json"))
            record["feedback"] = self._feedback_for(conn, request_id)
        return record

    def get(self, request_id: str, viewer_role: str) -> dict | None:
        record = self.get_raw(request_id)
        if record is None:
            return None
        return self._redact_for(record, viewer_role)

    def list(self, viewer_role: str, limit: int = 50, user_id: str | None = None) -> list[dict]:
        query = "SELECT request_id, created_at, user_id, role, mode, status, question, visibilities FROM audit_log"
        params: list = []
        if user_id:
            query += " WHERE user_id = ?"
            params.append(user_id)
        query += " ORDER BY created_at DESC, rowid DESC LIMIT ?"
        params.append(limit)
        with self._conn() as conn:
            rows = [dict(r) for r in conn.execute(query, params).fetchall()]
            counts = dict(conn.execute("SELECT request_id, COUNT(*) FROM feedback GROUP BY request_id").fetchall())
        out = []
        for row in rows:
            visibilities = json.loads(row["visibilities"])
            cleared = can_view_all(viewer_role, visibilities)
            out.append({
                "request_id": row["request_id"], "created_at": row["created_at"], "user_id": row["user_id"],
                "role": row["role"], "mode": row["mode"], "status": row["status"],
                "question": row["question"] if cleared else REDACTED,
                "restricted": not cleared, "feedback_count": counts.get(row["request_id"], 0),
            })
        return out

    def all_feedback(self) -> list[dict]:
        with self._conn() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM feedback ORDER BY feedback_id").fetchall()]

    @staticmethod
    def _redact_for(record: dict, viewer_role: str) -> dict:
        if can_view_all(viewer_role, record["visibilities"]):
            record["restricted"] = False
            return record
        response = record["response"]
        response["answer"] = REDACTED
        response["question"] = REDACTED
        record["question"] = REDACTED
        response["claims"] = []
        response["differences"] = []
        response["missing_evidence"] = None
        for citation in response.get("citations", []):
            citation["quote"] = REDACTED
        for passage in response.get("retrieved", []):
            passage["text"] = REDACTED
        for item in record.get("feedback", []):
            item["comment"] = REDACTED
            item["corrected_answer"] = REDACTED
        record["restricted"] = True
        return record
