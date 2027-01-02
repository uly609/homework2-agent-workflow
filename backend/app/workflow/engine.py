from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from pathlib import Path

from app.workflow.agents import FixAgent, ReportAgent, ReviewAgent, VerifyAgent
from app.workflow.config import WorkflowConfig, load_workflow_config
from app.workflow.models import WorkflowResult, WorkflowState
from app.workflow.registry import AgentRegistry, build_default_registry
from app.workflow.store import WorkflowRunStore

_CORE_STAGES = frozenset({"review", "fix", "verify", "report"})


class WorkflowEngine:
    """Declarative multi-Agent workflow supporting pluggable stages, approval gates, and rollback."""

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
        registry: AgentRegistry | None = None,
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
                rollback_on_static_regression=base_cfg.rollback_on_static_regression,
                stages=base_cfg.stages,
            )
        self.config = base_cfg
        self.reviewer = reviewer if reviewer is not None else ReviewAgent(memory_path)
        self.fixer = fixer if fixer is not None else FixAgent()
        self.verifier = verifier if verifier is not None else VerifyAgent()
        self.reporter = reporter if reporter is not None else ReportAgent()
        self.registry = registry if registry is not None else build_default_registry()
        self.store = WorkflowRunStore(store_path or Path(".homework2/runs.json"))

    async def _run_custom_stages(self, state: WorkflowState, stage_names: list[str]) -> bool:
        """Execute declarative registered stages; returns True if any stage marks itself 'blocked'."""
        for stage in stage_names:
            if stage in _CORE_STAGES:
                continue
            if not self.registry.has(stage):
                raise KeyError(f"declarative stage is not registered: {stage}")
            state.send("workflow", stage, "stage_requested", {"stage": stage})
            await self.registry.run_stage(stage, state)
            if state.node_statuses.get(stage) == "blocked":
                state.send("workflow", "workflow", "stage_blocked_fix", {"stage": stage})
                return True
        return False

    @staticmethod
    def _split_custom_stages(stages: tuple[str, ...]) -> tuple[list[str], list[str]]:
        """Partition custom stages into pre-fix (between review and fix/report) and post-fix (before report)."""
        fix_idx = stages.index("fix") if "fix" in stages else stages.index("report")
        report_idx = stages.index("report")
        pre_fix = [s for s in stages[:fix_idx] if s not in _CORE_STAGES]
        post_fix = [s for s in stages[fix_idx:report_idx] if s not in _CORE_STAGES]
        return pre_fix, post_fix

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
        if cfg.run_tests and "verify" in cfg.stages and test_code and test_code.strip():
            state.send("workflow", "verify_agent", "verify_requested", {"phase": "baseline"})
            self.verifier.run(state, phase="baseline", timeout_sec=cfg.test_timeout_sec)

        state.send("workflow", "review_agent", "review_requested", {"source": "original_code", "round": 1})
        await self.reviewer.run(state)

        pre_fix, post_fix = self._split_custom_stages(cfg.stages)
        blocked = await self._run_custom_stages(state, pre_fix)
        if blocked or "fix" not in cfg.stages:
            state.node_statuses["fix_agent"] = "skipped"
            await self._run_custom_stages(state, post_fix)
            return self._finalize(state)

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
            auto_fix_rules=tuple(state.config.get("auto_fix_rules", ("PY002", "PY011"))),
            run_tests=bool(state.config.get("run_tests", True)),
            test_timeout_sec=float(state.config.get("test_timeout_sec", 8.0)),
            rollback_on_test_failure=bool(state.config.get("rollback_on_test_failure", True)),
            rollback_on_static_regression=bool(state.config.get("rollback_on_static_regression", False)),
            stages=tuple(state.config.get("stages", ("review", "fix", "verify", "report"))),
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

        _, post_fix = self._split_custom_stages(cfg.stages)
        if not approved:
            state.node_statuses["fix_agent"] = "skipped"
            await self._run_custom_stages(state, post_fix)
            return self._finalize(state)

        state.status = "running"
        rolled_back = await self._apply_verify_and_rereview(state, cfg, proposal, state.rounds_executed)
        if rolled_back:
            await self._run_custom_stages(state, post_fix)
            return self._finalize(state)
        if state.rounds_executed < cfg.max_rounds and state.review_runs[-1].issues:
            return await self._continue_fix_loop(state, cfg, start_round=state.rounds_executed + 1)
        await self._run_custom_stages(state, post_fix)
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

        _, post_fix = self._split_custom_stages(cfg.stages)
        await self._run_custom_stages(state, post_fix)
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
        before_issues = state.review_runs[-1].issues
        before_error_count = sum(1 for i in before_issues if i.severity == "error")
        self.fixer.apply_proposal(state, proposal)

        # Real subprocess test verification + automatic rollback if patch regresses tests
        if cfg.run_tests and "verify" in cfg.stages:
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

        # Optional static-regression rollback gate
        if cfg.rollback_on_static_regression:
            after_issues = state.review_runs[-1].issues
            after_error_count = sum(1 for i in after_issues if i.severity == "error")
            if len(after_issues) > len(before_issues) or after_error_count > before_error_count:
                state.current_code = before_code
                state.patches = state.patches[:before_patch_count]
                state.node_statuses["fix_agent"] = "rolled_back"
                state.send(
                    "workflow",
                    "fix_agent",
                    "patch_rolled_back_static_regression",
                    {
                        "round": round_idx,
                        "before_issues": len(before_issues),
                        "after_issues": len(after_issues),
                    },
                )
                return True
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
