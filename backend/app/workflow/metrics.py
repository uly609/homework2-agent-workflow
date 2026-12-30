from __future__ import annotations

from typing import Any

from app.workflow.models import WorkflowState


def summarize_run_metrics(state: WorkflowState) -> dict[str, Any]:
    """Compute objective convergence, patch, and verification metrics for a single workflow run."""
    initial_issues = len(state.review_runs[0].issues) if state.review_runs else 0
    final_issues = len(state.review_runs[-1].issues) if state.review_runs else 0
    resolved_issues = max(0, initial_issues - final_issues)
    convergence_rate = round(resolved_issues / initial_issues, 4) if initial_issues > 0 else 1.0

    executed_tests = [t for t in state.test_runs if t.get("executed")]
    passed_tests = [t for t in executed_tests if t.get("ok")]
    rolled_back = any(m.kind in {"patch_rolled_back", "patch_rolled_back_test_failure"} for m in state.messages)

    return {
        "workflow_id": state.workflow_id,
        "status": state.status,
        "initial_issues": initial_issues,
        "final_issues": final_issues,
        "resolved_issues": resolved_issues,
        "convergence_rate": convergence_rate,
        "review_rounds": len(state.review_runs),
        "patches_applied": len(state.patches),
        "rolled_back": rolled_back,
        "tests_executed": len(executed_tests),
        "tests_passed": len(passed_tests),
        "total_test_ms": sum(int(t.get("duration_ms", 0)) for t in executed_tests),
        "message_count": len(state.messages),
    }


def summarize_store_metrics(runs: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate summary statistics across persisted workflow runs."""
    total = len(runs)
    if total == 0:
        return {
            "total_runs": 0,
            "completed_runs": 0,
            "awaiting_approval_runs": 0,
            "verified_pass_runs": 0,
            "total_patches": 0,
        }
    return {
        "total_runs": total,
        "completed_runs": sum(1 for r in runs if r.get("status") == "completed"),
        "awaiting_approval_runs": sum(1 for r in runs if r.get("status") == "awaiting_approval"),
        "verified_pass_runs": sum(1 for r in runs if r.get("verification_passed") is True),
        "total_patches": sum(int(r.get("patch_count", 0)) for r in runs),
    }
