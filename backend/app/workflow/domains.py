from __future__ import annotations

import difflib
import re
from pathlib import Path
from typing import Any

from app.code_agent.schemas import CodeAgentResponse, CodeIssue
from app.workflow.config import WorkflowConfig
from app.workflow.engine import WorkflowEngine
from app.workflow.models import WorkflowState

_INSECURE_HTTP = re.compile(r"http://(?!(?:localhost|127\.0\.0\.1)\b)([A-Za-z0-9.-]+)")
_TODO_RE = re.compile(r"\b(?:TODO|TBD|FIXME)\b")


class DocReviewAgent:
    """Second-domain Reviewer: audits Markdown specs for DOC001-DOC004 without touching WorkflowEngine."""

    async def run(self, state: WorkflowState) -> None:
        state.node_statuses["review_agent"] = "running"
        lines = state.current_code.splitlines()
        issues: list[CodeIssue] = []

        if not any(line.startswith("# ") for line in lines):
            issues.append(
                CodeIssue(
                    rule_id="DOC001",
                    severity="warning",
                    line=1,
                    message="文档缺少一级标题（# Title）。",
                    suggestion="在文档开头添加 `# 文档标题`。",
                )
            )

        in_fence = False
        for idx, line in enumerate(lines, 1):
            stripped = line.strip()
            if stripped.startswith("```"):
                if not in_fence and stripped == "```":
                    issues.append(
                        CodeIssue(
                            rule_id="DOC004",
                            severity="info",
                            line=idx,
                            message="代码块未标注语言标识符。",
                            suggestion="为围栏代码块补充语言标识（如 ```python 或 ```text）。",
                        )
                    )
                in_fence = not in_fence
            if _INSECURE_HTTP.search(line):
                issues.append(
                    CodeIssue(
                        rule_id="DOC002",
                        severity="warning",
                        line=idx,
                        message="文档包含非本机明文 http:// 外部链接。",
                        suggestion="将外部链接升级为 https://。",
                    )
                )
            if _TODO_RE.search(line):
                issues.append(
                    CodeIssue(
                        rule_id="DOC003",
                        severity="error",
                        line=idx,
                        message="文档仍残留未完成的 TODO/TBD/FIXME 占位符。",
                        suggestion="补全待定内容后再发布文档。",
                    )
                )

        response = CodeAgentResponse(
            task="review",
            answer=f"文档审计完成，发现 {len(issues)} 项规范问题。",
            issues=issues,
            tool_results=[],
            trace=[],
            memory_used=[],
            degraded_mode=["doc_domain_offline"],
        )
        state.review_runs.append(response)
        state.node_statuses["review_agent"] = "passed"
        state.send(
            "doc_review_agent",
            "workflow",
            "review_completed",
            {"run": len(state.review_runs), "issue_count": len(issues), "rules": [i.rule_id for i in issues]},
        )


class DocFixAgent:
    """Second-domain Fixer: safely upgrades http:// links (DOC002) and bare code fences (DOC004)."""

    def propose(self, state: WorkflowState, allowed_rules: tuple[str, ...] = ("DOC002", "DOC004")) -> dict[str, Any] | None:
        review = state.review_runs[-1]
        allowed = set(allowed_rules)
        lines = state.current_code.splitlines(keepends=True)
        fixed_by_rule: dict[str, list[int]] = {}

        for issue in review.issues:
            if issue.rule_id not in allowed or issue.line is None:
                continue
            idx = issue.line - 1
            if idx < 0 or idx >= len(lines):
                continue
            if issue.rule_id == "DOC002":
                updated = _INSECURE_HTTP.sub(r"https://\1", lines[idx])
                if updated != lines[idx]:
                    lines[idx] = updated
                    fixed_by_rule.setdefault("DOC002", []).append(issue.line)
            elif issue.rule_id == "DOC004":
                ending = "\n" if lines[idx].endswith("\n") else ""
                if lines[idx].strip() == "```":
                    indent = lines[idx][: len(lines[idx]) - len(lines[idx].lstrip())]
                    lines[idx] = f"{indent}```text{ending}"
                    fixed_by_rule.setdefault("DOC004", []).append(issue.line)

        candidate = "".join(lines)
        changed = sorted({ln for lns in fixed_by_rule.values() for ln in lns})
        if not changed or candidate == state.current_code:
            return None

        diff = "".join(
            difflib.unified_diff(
                state.current_code.splitlines(keepends=True),
                candidate.splitlines(keepends=True),
                fromfile="before.md",
                tofile="after.md",
            )
        )
        descs = {
            "DOC002": "将明文 http:// 外部链接安全升级为 https://",
            "DOC004": "为裸围栏代码块补充 text 语言标识",
        }
        return {
            "before": state.current_code,
            "after": candidate,
            "diff": diff,
            "changed_lines": changed,
            "entries": [
                {"rule_id": r, "lines": sorted(set(lns)), "description": descs[r]}
                for r, lns in sorted(fixed_by_rule.items())
            ],
        }

    def apply_proposal(self, state: WorkflowState, proposal: dict[str, Any]) -> None:
        state.current_code = proposal["after"]
        for entry in proposal["entries"]:
            state.patches.append(
                {
                    "agent": "doc_fix_agent",
                    "rule_id": entry["rule_id"],
                    "lines": entry["lines"],
                    "description": entry["description"],
                    "before": proposal["before"],
                    "after": proposal["after"],
                }
            )
        state.node_statuses["fix_agent"] = "passed"
        state.send(
            "doc_fix_agent",
            "workflow",
            "fix_completed",
            {"applied": True, "changed_lines": proposal["changed_lines"]},
        )


class DocVerifyAgent:
    """Second-domain Verifier: checks balanced Markdown code fences."""

    def run(self, state: WorkflowState, phase: str = "post_patch", timeout_sec: float = 8.0) -> dict[str, Any]:
        del timeout_sec
        state.node_statuses["verify_agent"] = "running"
        fence_count = sum(1 for ln in state.current_code.splitlines() if ln.strip().startswith("```"))
        ok = fence_count % 2 == 0
        receipt = {
            "phase": phase,
            "executed": True,
            "ok": ok,
            "exit_code": 0 if ok else 1,
            "duration_ms": 1,
            "stdout": f"fence_count={fence_count}",
            "stderr": "" if ok else "unclosed markdown code fence",
        }
        state.test_runs.append(receipt)
        state.node_statuses["verify_agent"] = "passed" if ok else "failed"
        state.send("doc_verify_agent", "workflow", "verify_completed", {"phase": phase, "ok": ok})
        return receipt


class DocReportAgent:
    """Second-domain Reporter: outputs Markdown audit summary for technical specs."""

    def run(self, state: WorkflowState) -> None:
        state.node_statuses["report_agent"] = "running"
        initial = state.review_runs[0]
        final = state.review_runs[-1]
        latest_ok = state.test_runs[-1]["ok"] if state.test_runs else True
        state.verification_passed = len(final.issues) == 0 and latest_ok
        state.report_markdown = (
            f"# 文档规范多 Agent 审计报告 (`{state.workflow_id}`)\n\n"
            f"- 问题收敛：`{len(initial.issues)}` → `{len(final.issues)}`\n"
            f"- 自动润色补丁数：`{len(state.patches)}`\n"
            f"- 验收通过：`{'是' if state.verification_passed else '否'}`\n"
        )
        state.node_statuses["report_agent"] = "passed"
        state.send(
            "doc_report_agent",
            "workflow",
            "report_generated",
            {"remaining_issues": len(final.issues), "verification_passed": state.verification_passed},
        )


def build_doc_audit_engine(store_path: Path | None = None, *, approval_policy: str = "auto") -> WorkflowEngine:
    """Construct a complete second-domain workflow on top of the unmodified WorkflowEngine."""
    cfg = WorkflowConfig(
        name="doc_audit",
        approval_policy=approval_policy,
        max_rounds=2,
        auto_fix_rules=("DOC002", "DOC004"),
        run_tests=True,
        rollback_on_test_failure=True,
        rollback_on_static_regression=True,
    )
    return WorkflowEngine(
        store_path=store_path,
        config=cfg,
        reviewer=DocReviewAgent(),
        fixer=DocFixAgent(),
        verifier=DocVerifyAgent(),
        reporter=DocReportAgent(),
    )
