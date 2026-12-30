from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional

from app.code_agent.schemas import CodeAgentResponse


@dataclass
class WorkflowMessage:
    sequence: int
    sender: str
    recipient: str
    kind: str
    payload: dict[str, Any]
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


@dataclass
class WorkflowState:
    workflow_id: str
    original_code: str
    current_code: str
    test_code: Optional[str] = None
    config: dict[str, Any] = field(default_factory=dict)
    node_statuses: dict[str, str] = field(
        default_factory=lambda: {
            "review_agent": "pending",
            "fix_agent": "pending",
            "verify_agent": "pending",
            "report_agent": "pending",
        }
    )
    messages: list[WorkflowMessage] = field(default_factory=list)
    patches: list[dict[str, Any]] = field(default_factory=list)
    pending_patch: Optional[dict[str, Any]] = None
    approval_history: list[dict[str, Any]] = field(default_factory=list)
    test_runs: list[dict[str, Any]] = field(default_factory=list)
    review_runs: list[CodeAgentResponse] = field(default_factory=list)
    rounds_executed: int = 0
    verification_passed: bool = False
    report_markdown: str = ""
    status: str = "created"
    error: Optional[str] = None
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def send(self, sender: str, recipient: str, kind: str, payload: dict[str, Any]) -> None:
        self.updated_at = datetime.now(timezone.utc).isoformat()
        self.messages.append(
            WorkflowMessage(
                sequence=len(self.messages) + 1,
                sender=sender,
                recipient=recipient,
                kind=kind,
                payload=payload,
            )
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "workflow_id": self.workflow_id,
            "status": self.status,
            "config": self.config,
            "node_statuses": self.node_statuses,
            "rounds_executed": self.rounds_executed,
            "verification_passed": self.verification_passed,
            "original_code": self.original_code,
            "final_code": self.current_code,
            "current_code": self.current_code,
            "test_code": self.test_code,
            "patches": self.patches,
            "pending_patch": self.pending_patch,
            "approval_history": self.approval_history,
            "test_runs": self.test_runs,
            "review_runs": [r.model_dump(mode="json") for r in self.review_runs],
            "report_markdown": self.report_markdown,
            "messages": [asdict(m) for m in self.messages],
            "error": self.error,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> WorkflowState:
        return cls(
            workflow_id=str(raw["workflow_id"]),
            original_code=str(raw["original_code"]),
            current_code=str(raw.get("current_code", raw.get("final_code", raw["original_code"]))),
            test_code=raw.get("test_code"),
            config=dict(raw.get("config") or {}),
            node_statuses=dict(raw.get("node_statuses") or {}),
            messages=[WorkflowMessage(**m) for m in raw.get("messages", [])],
            patches=list(raw.get("patches", [])),
            pending_patch=raw.get("pending_patch"),
            approval_history=list(raw.get("approval_history", [])),
            test_runs=list(raw.get("test_runs", [])),
            review_runs=[CodeAgentResponse.model_validate(r) for r in raw.get("review_runs", [])],
            rounds_executed=int(raw.get("rounds_executed", 0)),
            verification_passed=bool(raw.get("verification_passed", False)),
            report_markdown=str(raw.get("report_markdown", "")),
            status=str(raw.get("status", "created")),
            error=raw.get("error"),
            created_at=str(raw.get("created_at", datetime.now(timezone.utc).isoformat())),
            updated_at=str(raw.get("updated_at", datetime.now(timezone.utc).isoformat())),
        )


@dataclass
class WorkflowResult:
    state: WorkflowState

    @property
    def final_review(self) -> CodeAgentResponse:
        return self.state.review_runs[-1]

    def to_dict(self) -> dict[str, Any]:
        return self.state.to_dict()
