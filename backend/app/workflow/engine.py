from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from pathlib import Path

from app.workflow.agents import FixAgent, ReportAgent, ReviewAgent, VerifyAgent
from app.workflow.config import WorkflowConfig, load_workflow_config
from app.workflow.models import WorkflowResult, WorkflowState
from app.workflow.store import WorkflowRunStore


class WorkflowEngine:
    """4-Agent workflow: ReviewAgent -> FixAgent (+ optional human approval) -> VerifyAgent (+ rollback) -> ReportAgent."""

    def __init__(
        self,
        memory_path: Path | None = None,
        store_path: Path | None = None,
        max_rounds: int | None = None,
        config: str | Path | WorkflowConfig | None = None,
        *,
        reviewer: ReviewAgent | None = None,
        fixer: FixAgent | None = None,
        verifier: VerifyAgent | None = None,
        reporter: ReportAgent | None = None,
    ) -> None:
        base_cfg = load_workflow_config(config)
        if max_rounds is not None:
            base_cfg = WorkflowConfig(
                name=base_cfg.name,
                approval_policy=base_cfg.approval_policy,
                max_rounds=max(1, min(5, max_rounds)),
                auto_fix_rules=base_cfg.auto_fix_rules,
                run_tests=base_cfg.run_tests,
                test_timeout_sec=base_cfg.test_timeout_sec,
                rollback_on_test_failure=base_cfg.rollback_on_test_failure,
            )
        self.config = base_cfg
        self.reviewer = reviewer if reviewer is not None else ReviewAgent(memory_path)
        self.fixer = fixer if fixer is not None else FixAgent()
        self.verifier = verifier if verifier is not None else VerifyAgent()
        self.reporter = reporter if reporter is not None else ReportAgent()
        self.store = WorkflowRunStore(store_path or Path(".homework2/runs.json"))

    async def run(
        self,
        code: str,
        workflow_id: str | None = None,
        test_code: str | None = None,
        config: str | Path | WorkflowConfig | None = None,
    ) -> WorkflowResult:
        if not code.strip():
            raise ValueError("code must not be empty")
        cfg = load_workflow_config(config) if config is not None else self.config
        state = WorkflowState(
            workflow_id=workflow_id or f"wf-{uuid.uuid4().hex[:8]}",
            original_code=code,
            current_code=code,
            test_code=test_code,
            config=cfg.to_dict(),
            status="running",
        )

        # Optional baseline subprocess test check before any edits
        if cfg.run_tests and test_code and test_code.strip():
            state.send("workflow", "verify_agent", "verify_requested", {"phase": "baseline"})
            self.verifier.run(state, phase="baseline", timeout_sec=cfg.test_timeout_sec)

        state.send("workflow", "review_agent", "review_requested", {"source": "original_code", "round": 1})
        await self.reviewer.run(state)

        return await self._continue_fix_loop(state, cfg, start_round=1)

    async def resume(self, workflow_id: str, approved: bool = True, feedback: str = "") -> WorkflowResult:
        state = self.store.load(workflow_id)
        if state is None:
            raise KeyError(f"workflow run not found: {workflow_id}")
        if state.status != "awaiting_approval" or not state.pending_patch:
            raise ValueError(f"workflow {workflow_id} is not awaiting approval (status={state.status})")

        cfg = WorkflowConfig(
            name=str(state.config.get("name", "default")),
            approval_policy=str(state.config.get("approval_policy", "manual")),
            max_rounds=int(state.config.get("max_rounds", 2)),
            auto_fix_rules=tuple(state.config.get("auto_fix_rules", ("PY002", "PY007"))),
            run_tests=bool(state.config.get("run_tests", True)),
            test_timeout_sec=float(state.config.get("test_timeout_sec", 8.0)),
            rollback_on_test_failure=bool(state.config.get("rollback_on_test_failure", True)),
        )

        proposal = state.pending_patch
        state.pending_patch = None
        state.approval_history.append(
            {
                "round": state.rounds_executed,
                "approved": bool(approved),
                "feedback": feedback.strip(),
                "at": datetime.now(timezone.utc).isoformat(),
            }
        )
        state.send(
            "human_reviewer",
            "workflow",
            "approval_decided",
            {"approved": bool(approved), "feedback": feedback.strip(), "round": state.rounds_executed},
        )

        if not approved:
            state.node_statuses["fix_agent"] = "skipped"
            return self._finalize(state)

        state.status = "running"
        rolled_back = await self._apply_verify_and_rereview(state, cfg, proposal, state.rounds_executed)
        if rolled_back:
            return self._finalize(state)
        if state.rounds_executed < cfg.max_rounds and state.review_runs[-1].issues:
            return await self._continue_fix_loop(state, cfg, start_round=state.rounds_executed + 1)
        return self._finalize(state)

    async def _continue_fix_loop(self, state: WorkflowState, cfg: WorkflowConfig, start_round: int) -> WorkflowResult:
        for round_idx in range(start_round, cfg.max_rounds + 1):
            if not state.review_runs[-1].issues:
                if round_idx == 1:
                    state.node_statuses["fix_agent"] = "skipped"
                    state.send("workflow", "workflow", "fix_skipped", {"reason": "no_issues_found"})
                break

            state.rounds_executed = round_idx
            state.node_statuses["fix_agent"] = "running"
            state.send(
                "workflow",
                "fix_agent",
                "fix_requested",
                {"based_on_review_run": len(state.review_runs), "round": round_idx},
            )
            proposal = self.fixer.propose(state, allowed_rules=cfg.auto_fix_rules)
            if proposal is None:
                state.node_statuses["fix_agent"] = "skipped"
                unresolved = sorted({i.rule_id for i in state.review_runs[-1].issues})
                state.send(
                    "fix_agent",
                    "workflow",
                    "fix_completed",
                    {"applied": False, "changed_lines": [], "unresolved_rules": unresolved},
                )
                break

            if cfg.approval_policy == "manual":
                state.pending_patch = proposal
                state.status = "awaiting_approval"
                state.node_statuses["fix_agent"] = "awaiting_approval"
                state.send(
                    "workflow",
                    "human_reviewer",
                    "approval_requested",
                    {"round": round_idx, "changed_lines": proposal["changed_lines"], "diff": proposal["diff"]},
                )
                self.store.save(state)
                return WorkflowResult(state)

            rolled_back = await self._apply_verify_and_rereview(state, cfg, proposal, round_idx)
            if rolled_back:
                break

        return self._finalize(state)

    async def _apply_verify_and_rereview(
        self,
        state: WorkflowState,
        cfg: WorkflowConfig,
        proposal: dict,
        round_idx: int,
    ) -> bool:
        before_code = state.current_code
        before_patch_count = len(state.patches)
        self.fixer.apply_proposal(state, proposal)

        # Real subprocess test verification + automatic rollback if patch regresses tests
        if cfg.run_tests:
            state.send("workflow", "verify_agent", "verify_requested", {"phase": f"round_{round_idx}_post_patch"})
            receipt = self.verifier.run(state, phase=f"round_{round_idx}_post_patch", timeout_sec=cfg.test_timeout_sec)
            if receipt["executed"] and not receipt["ok"] and cfg.rollback_on_test_failure:
                state.current_code = before_code
                state.patches = state.patches[:before_patch_count]
                state.node_statuses["fix_agent"] = "rolled_back"
                state.send(
                    "workflow",
                    "fix_agent",
                    "patch_rolled_back_test_failure",
                    {"round": round_idx, "exit_code": receipt["exit_code"]},
                )
                return True

        state.send("workflow", "review_agent", "review_requested", {"source": "patched_code", "round": round_idx + 1})
        await self.reviewer.run(state)
        return False

    def _finalize(self, state: WorkflowState) -> WorkflowResult:
        state.status = "completed"
        if state.node_statuses.get("verify_agent") == "pending":
            state.node_statuses["verify_agent"] = "skipped"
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
        self.store.save(state)
        return WorkflowResult(state)

    def run_sync(
        self,
        code: str,
        workflow_id: str | None = None,
        test_code: str | None = None,
        config: str | Path | WorkflowConfig | None = None,
    ) -> WorkflowResult:
        return asyncio.run(self.run(code, workflow_id=workflow_id, test_code=test_code, config=config))

    def resume_sync(self, workflow_id: str, approved: bool = True, feedback: str = "") -> WorkflowResult:
        return asyncio.run(self.resume(workflow_id, approved=approved, feedback=feedback))
