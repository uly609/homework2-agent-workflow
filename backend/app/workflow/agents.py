from __future__ import annotations

import ast
import difflib
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from app.code_agent import CodeAgentRequest, CodeReviewAgent
from app.code_agent.memory import ConversationMemory
from app.workflow.models import WorkflowState


class ReviewAgent:
    """Reuses the Homework 1 review agent and publishes findings to shared state."""

    def __init__(self, memory_path: Path | None = None) -> None:
        memory = ConversationMemory(memory_path or Path(".homework2/memory.json"))
        self.agent = CodeReviewAgent(memory=memory)

    async def run(self, state: WorkflowState) -> None:
        state.node_statuses["review_agent"] = "running"
        response = await self.agent.run(
            CodeAgentRequest(
                task="review",
                code=state.current_code,
                session_id=state.workflow_id,
            )
        )
        state.review_runs.append(response)
        state.node_statuses["review_agent"] = "passed"
        state.send(
            "review_agent",
            "workflow",
            "review_completed",
            {
                "run": len(state.review_runs),
                "issue_count": len(response.issues),
                "rules": [issue.rule_id for issue in response.issues],
            },
        )


class FixAgent:
    """Proposes and applies safe, AST-verified patches (PY002, PY006, PY011, PY012)."""

    _BARE_EXCEPT = re.compile(r"^(?P<indent>[ \t]*)except[ \t]*:(?P<tail>[ \t]*(?:#.*)?)$")
    _SIMPLE_IMPORT = re.compile(
        r"^[ \t]*import[ \t]+[A-Za-z_][A-Za-z0-9_.]*(?:[ \t]+as[ \t]+[A-Za-z_][A-Za-z0-9_]*)?[ \t]*(?:#.*)?$"
    )
    _TUPLE_ASSERT = re.compile(
        r"^(?P<indent>[ \t]*)assert[ \t]+\((?P<inner>[^()]+,[^()]+)\)(?P<tail>[ \t]*(?:#.*)?)$"
    )
    _EQ_NONE = re.compile(r"(?<!['\"])\b==\s*None\b")
    _NEQ_NONE = re.compile(r"(?<!['\"])\b!=\s*None\b")

    def propose(self, state: WorkflowState, allowed_rules: tuple[str, ...] = ("PY002", "PY011")) -> dict[str, Any] | None:
        """Build an AST-verified patch proposal without mutating state.current_code yet."""
        review = state.review_runs[-1]
        allowed = set(allowed_rules)
        lines = state.current_code.splitlines(keepends=True)
        fixed_by_rule: dict[str, list[int]] = {}

        for issue in review.issues:
            if issue.rule_id not in allowed or issue.line is None:
                continue
            index = issue.line - 1
            if index < 0 or index >= len(lines):
                continue
            ending = "\n" if lines[index].endswith("\n") else ""
            body = lines[index][:-1] if ending else lines[index]

            if issue.rule_id == "PY002":
                match = self._BARE_EXCEPT.match(body)
                if match:
                    lines[index] = f"{match.group('indent')}except Exception:{match.group('tail')}{ending}"
                    fixed_by_rule.setdefault("PY002", []).append(issue.line)
            elif issue.rule_id == "PY011":
                if self._SIMPLE_IMPORT.match(body):
                    lines[index] = ""
                    fixed_by_rule.setdefault("PY011", []).append(issue.line)
            elif issue.rule_id == "PY006":
                match = self._TUPLE_ASSERT.match(body)
                if match:
                    lines[index] = f"{match.group('indent')}assert {match.group('inner').strip()}{match.group('tail')}{ending}"
                    fixed_by_rule.setdefault("PY006", []).append(issue.line)
            elif issue.rule_id == "PY012":
                updated = re.sub(r"==[ \t]*None\b", "is None", body)
                updated = re.sub(r"!=[ \t]*None\b", "is not None", updated)
                if updated != body:
                    lines[index] = f"{updated}{ending}"
                    fixed_by_rule.setdefault("PY012", []).append(issue.line)

        candidate = "".join(lines)
        changed_lines = sorted({ln for lns in fixed_by_rule.values() for ln in lns})
        if not changed_lines or candidate == state.current_code:
            return None

        try:
            ast.parse(candidate)
        except SyntaxError as exc:
            state.send(
                "fix_agent",
                "workflow",
                "patch_rolled_back",
                {"reason": f"ast_syntax_guard_failed: {exc.msg}", "lines": changed_lines},
            )
            return None

        diff = "".join(
            difflib.unified_diff(
                state.current_code.splitlines(keepends=True),
                candidate.splitlines(keepends=True),
                fromfile="before.py",
                tofile="after.py",
            )
        )
        descriptions = {
            "PY002": "将裸 except: 安全收敛为 except Exception:",
            "PY006": "去掉 assert 非空元组外层括号以恢复断言生效",
            "PY011": "移除未使用的独立顶层 import 语句",
            "PY012": "将 ==/!= None 收敛为 is None / is not None",
        }
        rules_fixed = [
            {"rule_id": rule_id, "lines": sorted(set(rule_lines)), "description": descriptions[rule_id]}
            for rule_id, rule_lines in sorted(fixed_by_rule.items())
        ]

        return {
            "before": state.current_code,
            "after": candidate,
            "diff": diff,
            "changed_lines": changed_lines,
            "entries": rules_fixed,
        }

    def apply_proposal(self, state: WorkflowState, proposal: dict[str, Any]) -> None:
        state.current_code = proposal["after"]
        for entry in proposal["entries"]:
            state.patches.append(
                {
                    "agent": "fix_agent",
                    "rule_id": entry["rule_id"],
                    "lines": entry["lines"],
                    "description": entry["description"],
                    "before": proposal["before"],
                    "after": proposal["after"],
                }
            )
        review = state.review_runs[-1]
        fixed_ids = {entry["rule_id"] for entry in proposal["entries"]}
        unresolved = sorted({i.rule_id for i in review.issues if i.rule_id not in fixed_ids})
        state.node_statuses["fix_agent"] = "passed"
        state.send(
            "fix_agent",
            "workflow",
            "fix_completed",
            {
                "applied": True,
                "changed_lines": proposal["changed_lines"],
                "fixed_rules": sorted(fixed_ids),
                "unresolved_rules": unresolved,
            },
        )


class VerifyAgent:
    """Runs real Python unittest verification in an isolated temp directory subprocess."""

    def run(
        self,
        state: WorkflowState,
        phase: str = "post_patch",
        timeout_sec: float = 8.0,
    ) -> dict[str, Any]:
        if not state.test_code or not state.test_code.strip():
            state.node_statuses["verify_agent"] = "skipped"
            receipt = {
                "phase": phase,
                "executed": False,
                "ok": True,
                "exit_code": 0,
                "duration_ms": 0,
                "stdout": "",
                "stderr": "未提供外部单元测试脚本，跳过子进程执行验证。",
            }
            state.test_runs.append(receipt)
            state.send("verify_agent", "workflow", "verify_skipped", {"phase": phase, "reason": "no_test_code"})
            return receipt

        state.node_statuses["verify_agent"] = "running"
        t0 = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="hw2-verify-") as tmp_dir:
            tmp_path = Path(tmp_dir)
            (tmp_path / "target.py").write_text(state.current_code, encoding="utf-8")
            (tmp_path / "test_target.py").write_text(state.test_code, encoding="utf-8")
            try:
                proc = subprocess.run(
                    [sys.executable, "-m", "unittest", "-v", "test_target.py"],
                    cwd=tmp_path,
                    capture_output=True,
                    text=True,
                    timeout=timeout_sec,
                    check=False,
                )
                ok = proc.returncode == 0
                exit_code = proc.returncode
                stdout = proc.stdout[:4000]
                stderr = proc.stderr[:4000]
            except subprocess.TimeoutExpired:
                ok = False
                exit_code = -1
                stdout = ""
                stderr = f"verification timed out after {timeout_sec}s"

        duration_ms = int((time.monotonic() - t0) * 1000)
        receipt = {
            "phase": phase,
            "executed": True,
            "ok": ok,
            "exit_code": exit_code,
            "duration_ms": duration_ms,
            "stdout": stdout,
            "stderr": stderr,
        }
        state.test_runs.append(receipt)
        state.node_statuses["verify_agent"] = "passed" if ok else "failed"
        state.send(
            "verify_agent",
            "workflow",
            "verify_completed",
            {"phase": phase, "ok": ok, "exit_code": exit_code, "duration_ms": duration_ms},
        )
        return receipt


class ReportAgent:
    """Verifies final AST validity, summarizes test receipts & diff, and generates Markdown audit report."""

    def run(self, state: WorkflowState) -> None:
        state.node_statuses["report_agent"] = "running"
        try:
            ast.parse(state.current_code)
            ast_ok = True
        except SyntaxError:
            ast_ok = False

        initial = state.review_runs[0]
        final = state.review_runs[-1]
        executed_tests = [r for r in state.test_runs if r.get("executed")]
        latest_test_ok = executed_tests[-1]["ok"] if executed_tests else True
        state.verification_passed = ast_ok and len(final.issues) == 0 and latest_test_ok

        diff_text = "".join(
            difflib.unified_diff(
                state.original_code.splitlines(keepends=True),
                state.current_code.splitlines(keepends=True),
                fromfile="before.py",
                tofile="after.py",
            )
        )

        lines = [
            f"# HW2 Multi-Agent Workflow Audit Report (`{state.workflow_id}`)",
            "",
            f"- **最终状态**：`{state.status}` · AST 校验：`{'通过' if ast_ok else '失败'}` · 全量门禁通过：`{'是' if state.verification_passed else '否'}`",
            f"- **配置策略**：`{state.config.get('name', 'default')}`（审批模式：`{state.config.get('approval_policy', 'auto')}`，最大返工轮次：`{state.config.get('max_rounds', 2)}`）",
            f"- **审查轮次**：{len(state.review_runs)} 轮 · **自动修复补丁数**：{len(state.patches)} · **子进程测试执行**：{len(executed_tests)} 次",
            f"- **问题收敛**：首轮 `{len(initial.issues)}` 项 → 终轮 `{len(final.issues)}` 项",
            "",
            "## 剩余问题清单",
            "",
        ]
        if final.issues:
            lines.append("| 严重度 | 规则 | 行号 | 描述 | 建议 |")
            lines.append("| --- | --- | --- | --- | --- |")
            for issue in final.issues:
                loc = f"L{issue.line}" if issue.line else "file"
                lines.append(f"| `{issue.severity}` | `{issue.rule_id}` | {loc} | {issue.message} | {issue.suggestion} |")
        else:
            lines.append("- 所有可检测静态问题已清零。")

        if executed_tests:
            lines += ["", "## 独立子进程测试验证回执", ""]
            for idx, tr in enumerate(executed_tests, 1):
                status_label = "PASS" if tr["ok"] else "FAIL"
                lines.append(
                    f"- 第 {idx} 次（`{tr['phase']}`）：**{status_label}** · exit={tr['exit_code']} · {tr['duration_ms']}ms"
                )

        if state.approval_history:
            lines += ["", "## 人工审批记录", ""]
            for item in state.approval_history:
                decision = "批准" if item["approved"] else "拒绝"
                fb = f"（意见：{item['feedback']}）" if item.get("feedback") else ""
                lines.append(f"- 第 {item['round']} 轮：**{decision}**{fb}")

        if diff_text.strip():
            lines += ["", "## 自动修复 Diff", "", "```diff", diff_text.rstrip(), "```"]

        lines += ["", "## Agent 协作消息日志", ""]
        for msg in state.messages:
            lines.append(f"{msg.sequence}. `{msg.sender}` → `{msg.recipient}` · **{msg.kind}**")

        state.report_markdown = "\n".join(lines) + "\n"
        state.node_statuses["report_agent"] = "passed"
        state.send(
            "report_agent",
            "workflow",
            "report_generated",
            {
                "ast_valid": ast_ok,
                "initial_issues": len(initial.issues),
                "remaining_issues": len(final.issues),
                "tests_executed": len(executed_tests),
                "verification_passed": state.verification_passed,
            },
        )
