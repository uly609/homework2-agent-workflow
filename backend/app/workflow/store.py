from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from app.workflow.models import WorkflowState


class SQLiteRunStore:
    """SQLite-backed persistence for workflow runs and indexed agent message events."""

    def __init__(self, path: str | Path = ".homework2/runs.db", limit: int = 100) -> None:
        self.path = Path(path)
        self.limit = max(1, limit)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS workflow_runs (
                    workflow_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    config_name TEXT NOT NULL,
                    approval_policy TEXT NOT NULL,
                    review_runs INTEGER NOT NULL,
                    patch_count INTEGER NOT NULL,
                    remaining_issues INTEGER NOT NULL,
                    verification_passed INTEGER NOT NULL,
                    updated_at TEXT NOT NULL,
                    state_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS workflow_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    workflow_id TEXT NOT NULL,
                    sequence INTEGER NOT NULL,
                    sender TEXT NOT NULL,
                    recipient TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_events_wf_seq
                ON workflow_events (workflow_id, sequence);
                """
            )

    def save(self, state: WorkflowState) -> None:
        data = state.to_dict()
        reviews = data.get("review_runs") or []
        remaining = len(reviews[-1].get("issues", [])) if reviews else 0
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO workflow_runs (
                    workflow_id, status, config_name, approval_policy,
                    review_runs, patch_count, remaining_issues,
                    verification_passed, updated_at, state_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    state.workflow_id,
                    state.status,
                    str((state.config or {}).get("name", "default")),
                    str((state.config or {}).get("approval_policy", "auto")),
                    len(reviews),
                    len(state.patches),
                    remaining,
                    1 if state.verification_passed else 0,
                    state.updated_at,
                    json.dumps(data, ensure_ascii=False),
                ),
            )
            conn.execute("DELETE FROM workflow_events WHERE workflow_id = ?", (state.workflow_id,))
            conn.executemany(
                """
                INSERT INTO workflow_events (
                    workflow_id, sequence, sender, recipient, kind, payload_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        state.workflow_id,
                        msg.sequence,
                        msg.sender,
                        msg.recipient,
                        msg.kind,
                        json.dumps(msg.payload, ensure_ascii=False),
                        msg.created_at,
                    )
                    for msg in state.messages
                ],
            )
            # Prune oldest runs beyond limit
            conn.execute(
                """
                DELETE FROM workflow_runs WHERE workflow_id NOT IN (
                    SELECT workflow_id FROM workflow_runs ORDER BY updated_at DESC LIMIT ?
                )
                """,
                (self.limit,),
            )

    def load(self, workflow_id: str) -> WorkflowState | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT state_json FROM workflow_runs WHERE workflow_id = ?",
                (workflow_id,),
            ).fetchone()
        if row is None:
            return None
        return WorkflowState.from_dict(json.loads(row["state_json"]))

    def list_summaries(self, *, status: str | None = None) -> list[dict[str, Any]]:
        query = (
            "SELECT workflow_id, status, config_name, approval_policy, review_runs, "
            "patch_count, remaining_issues, verification_passed, updated_at "
            "FROM workflow_runs"
        )
        params: tuple[Any, ...] = ()
        if status:
            query += " WHERE status = ?"
            params = (status,)
        query += " ORDER BY updated_at DESC LIMIT ?"
        params = (*params, self.limit)
        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [
            {
                "workflow_id": r["workflow_id"],
                "status": r["status"],
                "config_name": r["config_name"],
                "approval_policy": r["approval_policy"],
                "review_runs": int(r["review_runs"]),
                "patch_count": int(r["patch_count"]),
                "remaining_issues": int(r["remaining_issues"]),
                "verification_passed": bool(r["verification_passed"]),
                "updated_at": r["updated_at"],
            }
            for r in rows
        ]

    def list_events(self, workflow_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT sequence, sender, recipient, kind, payload_json, created_at
                FROM workflow_events
                WHERE workflow_id = ?
                ORDER BY sequence ASC
                """,
                (workflow_id,),
            ).fetchall()
        return [
            {
                "sequence": int(r["sequence"]),
                "sender": r["sender"],
                "recipient": r["recipient"],
                "kind": r["kind"],
                "payload": json.loads(r["payload_json"]),
                "created_at": r["created_at"],
            }
            for r in rows
        ]


class WorkflowRunStore:
    """Bounded local persistence (JSON by default, or SQLite when path ends with .db/.sqlite/.sqlite3)."""

    def __init__(self, path: str | Path = ".homework2/runs.json", limit: int = 30) -> None:
        self.path = Path(path)
        self.limit = max(1, limit)
        self._sqlite = (
            SQLiteRunStore(self.path, limit=max(self.limit, 100))
            if self.path.suffix.lower() in {".db", ".sqlite", ".sqlite3"}
            else None
        )

    def _read_all(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except (OSError, json.JSONDecodeError):
            return []

    def _write_all(self, rows: list[dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(rows[-self.limit :], ensure_ascii=False, indent=2), encoding="utf-8")

    def save(self, state: WorkflowState) -> None:
        if self._sqlite is not None:
            self._sqlite.save(state)
            return
        rows = [r for r in self._read_all() if r.get("workflow_id") != state.workflow_id]
        rows.append(state.to_dict())
        self._write_all(rows)

    def load(self, workflow_id: str) -> WorkflowState | None:
        if self._sqlite is not None:
            return self._sqlite.load(workflow_id)
        for row in reversed(self._read_all()):
            if row.get("workflow_id") == workflow_id:
                return WorkflowState.from_dict(row)
        return None

    def list_summaries(self, *, status: str | None = None) -> list[dict[str, Any]]:
        if self._sqlite is not None:
            return self._sqlite.list_summaries(status=status)
        summaries = []
        for row in reversed(self._read_all()):
            if status and row.get("status") != status:
                continue
            reviews = row.get("review_runs") or []
            summaries.append(
                {
                    "workflow_id": row.get("workflow_id"),
                    "status": row.get("status"),
                    "config_name": (row.get("config") or {}).get("name", "default"),
                    "approval_policy": (row.get("config") or {}).get("approval_policy", "auto"),
                    "review_runs": len(reviews),
                    "patch_count": len(row.get("patches") or []),
                    "remaining_issues": len(reviews[-1].get("issues", [])) if reviews else 0,
                    "verification_passed": bool(row.get("verification_passed", False)),
                    "updated_at": row.get("updated_at"),
                }
            )
        return summaries

    def list_events(self, workflow_id: str) -> list[dict[str, Any]]:
        if self._sqlite is not None:
            return self._sqlite.list_events(workflow_id)
        state = self.load(workflow_id)
        if state is None:
            return []
        return [
            {
                "sequence": m.sequence,
                "sender": m.sender,
                "recipient": m.recipient,
                "kind": m.kind,
                "payload": m.payload,
                "created_at": m.created_at,
            }
            for m in state.messages
        ]
