from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.workflow.models import WorkflowState


class WorkflowRunStore:
    """Bounded local JSON persistence for workflow runs (including paused human-approval runs)."""

    def __init__(self, path: str | Path = ".homework2/runs.json", limit: int = 30) -> None:
        self.path = Path(path)
        self.limit = max(1, limit)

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
        rows = [r for r in self._read_all() if r.get("workflow_id") != state.workflow_id]
        rows.append(state.to_dict())
        self._write_all(rows)

    def load(self, workflow_id: str) -> WorkflowState | None:
        for row in reversed(self._read_all()):
            if row.get("workflow_id") == workflow_id:
                return WorkflowState.from_dict(row)
        return None

    def list_summaries(self) -> list[dict[str, Any]]:
        summaries = []
        for row in reversed(self._read_all()):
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
