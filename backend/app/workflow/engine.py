from __future__ import annotations

import asyncio
import uuid
from pathlib import Path

from app.workflow.agents import FixAgent, ReportAgent, ReviewAgent
from app.workflow.models import WorkflowResult, WorkflowState


class WorkflowEngine:
    """Bounded multi-Agent workflow: ReviewAgent -> FixAgent -> Re-Review -> ReportAgent."""

    def __init__(self, memory_path: Path | None = None, max_rounds: int = 2) -> None:
        self.reviewer = ReviewAgent(memory_path)
        self.fixer = FixAgent()
        self.reporter = ReportAgent()
        self.max_rounds = max(1, max_rounds)

    async def run(self, code: str, workflow_id: str | None = None) -> WorkflowResult:
        if not code.strip():
            raise ValueError("code must not be empty")
        state = WorkflowState(
            workflow_id=workflow_id or str(uuid.uuid4()),
            original_code=code,
            current_code=code,
            status="running",
        )
        state.send("workflow", "review_agent", "review_requested", {"source": "original_code", "round": 1})
        await self.reviewer.run(state)

        for round_idx in range(1, self.max_rounds + 1):
            if not state.review_runs[-1].issues:
                if round_idx == 1:
                    state.send("workflow", "workflow", "fix_skipped", {"reason": "no_issues_found"})
                break
            state.rounds_executed = round_idx
            state.send(
                "workflow",
                "fix_agent",
                "fix_requested",
                {"based_on_review_run": len(state.review_runs), "round": round_idx},
            )
            applied = self.fixer.run(state)
            if not applied:
                break
            state.send(
                "workflow",
                "review_agent",
                "review_requested",
                {"source": "patched_code", "round": round_idx + 1},
            )
            await self.reviewer.run(state)

        state.status = "completed"
        state.send("workflow", "report_agent", "report_requested", {"review_runs": len(state.review_runs)})
        self.reporter.run(state)
        state.send(
            "workflow",
            "caller",
            "workflow_completed",
            {
                "review_runs": len(state.review_runs),
                "patch_count": len(state.patches),
                "remaining_issue_count": len(state.review_runs[-1].issues),
                "verification_passed": state.verification_passed,
            },
        )
        return WorkflowResult(state)

    def run_sync(self, code: str, workflow_id: str | None = None) -> WorkflowResult:
        return asyncio.run(self.run(code, workflow_id))
