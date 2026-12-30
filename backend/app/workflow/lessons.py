from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class LessonStore:
    """Persists lessons learned from rolled-back or human-rejected auto-fixes."""

    def __init__(self, path: str | Path = ".homework2/lessons.json", limit: int = 50) -> None:
        self.path = Path(path)
        self.limit = max(1, limit)

    def list_lessons(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except (OSError, json.JSONDecodeError):
            return []

    def record(self, rule_id: str, reason: str, source: str, workflow_id: str = "") -> dict[str, Any]:
        entry = {
            "rule_id": rule_id,
            "reason": reason,
            "source": source,
            "workflow_id": workflow_id,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        rows = self.list_lessons()
        rows.append(entry)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(rows[-self.limit :], ensure_ascii=False, indent=2), encoding="utf-8")
        return entry

    def blocked_rules(self) -> set[str]:
        """Return rule IDs that previously caused a test rollback or explicit rejection."""
        return {
            str(row["rule_id"])
            for row in self.list_lessons()
            if row.get("rule_id") and row.get("source") in {"test_rollback", "human_rejected"}
        }

    def clear(self) -> None:
        if self.path.exists():
            self.path.unlink()
