from __future__ import annotations

import ast
import difflib
import re
from pathlib import Path

from app.code_agent import CodeAgentRequest, CodeReviewAgent
from app.code_agent.memory import ConversationMemory
from app.workflow.models import WorkflowState


class ReviewAgent:
    """Reuses the Homework 1 review agent and publishes findings to shared state."""

    def __init__(self, memory_path: Path | None = None) -> None:
        memory = ConversationMemory(memory_path or Path(".homework2/memory.json"))
        self.agent = CodeReviewAgent(memory=memory)

    async def run(self, state: WorkflowState) -> None:
        response = await self.agent.run(
            CodeAgentRequest(
                task="review",
                code=state.current_code,
                session_id=state.workflow_id,
            )
        )
        state.review_runs.append(response)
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
    """Applies safe, narrow, AST-verified fixes (PY002 bare except & PY007 standalone unused import)."""

    _BARE_EXCEPT = re.compile(r"^(?P<indent>[ \t]*)except[ \t]*:(?P<tail>[ \t]*(?:#.*)?)$")
    _SIMPLE_IMPORT = re.compile(r"^[ \t]*import[ \t]+[A-Za-z_][A-Za-z0-9_.]*(?:[ \t]+as[ \t]+[A-Za-z_][A-Za-z0-9_]*)?[ \t]*(?:#.*)?$")
    _AUTO_FIX_RULES = {"PY002", "PY007"}

    def run(self, state: WorkflowState) -> bool:
        review = state.review_runs[-1]
        lines = state.current_code.splitlines(keepends=True)
        py002_lines: list[int] = []
        py007_lines: list[int] = []

        for issue in review.issues:
            if issue.line is None:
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
                    py002_lines.append(issue.line)
            elif issue.rule_id == "PY007":
                if self._SIMPLE_IMPORT.match(body):
                    lines[index] = ""
                    py007_lines.append(issue.line)

        candidate = "".join(lines)
        applied = False
        changed_lines = sorted(set(py002_lines + py007_lines))
        if changed_lines and candidate != state.current_code:
            # AST safety guard: never commit a patch that introduces a syntax error
            try:
                ast.parse(candidate)
            except SyntaxError as exc:
                state.send(
                    "fix_agent",
                    "workflow",
                    "patch_rolled_back",
                    {"reason": f"ast_syntax_guard_failed: {exc.msg}", "lines": changed_lines},
                )
            else:
                before = state.current_code
                state.current_code = candidate
                applied = True
                if py002_lines:
                    state.patches.append(
                        {
                            "agent": "fix_agent",
                            "rule_id": "PY002",
                            "lines": sorted(set(py002_lines)),
                            "description": "将裸 except: 安全收敛为 except Exception:",
                            "before": before,
                            "after": candidate,
                        }
                    )
                if py007_lines:
                    state.patches.append(
                        {
                            "agent": "fix_agent",
                            "rule_id": "PY007",
                            "lines": sorted(set(py007_lines)),
                            "description": "移除未使用的独立顶层 import 语句",
                            "before": before,
                            "after": candidate,
                        }
                    )

        unresolved = sorted(
            {
                issue.rule_id
                for issue in review.issues
                if issue.rule_id not in self._AUTO_FIX_RULES or (not applied and issue.rule_id in self._AUTO_FIX_RULES)
            }
        )
        state.send(
            "fix_agent",
            "workflow",
            "fix_completed",
            {
                "applied": applied,
                "changed_lines": changed_lines if applied else [],
                "unresolved_rules": unresolved,
            },
        )
        return applied


class ReportAgent:
    """Verifies final AST validity and generates a structured Markdown audit report."""

    def run(self, state: WorkflowState) -> None:
        try:
            ast.parse(state.current_code)
            ast_ok = True
        except SyntaxError:
            ast_ok = False

        initial = state.review_runs[0]
        final = state.review_runs[-1]
        state.verification_passed = ast_ok and len(final.issues) == 0

        diff_text = "".join(
            difflib.unified_diff(
                state.original_code.splitlines(keepends=True),
                state.current_code.splitlines(keepends=True),
                fromfile="before.py",
                tofile="after.py",
            )
        )

        lines = [
            f"# HW2 Multi-Agent Workflow Report (`{state.workflow_id}`)",
            "",
            f"- **最终状态**：`{state.status}` · AST 校验：`{'通过' if ast_ok else '失败'}` · 全量清零：`{'是' if state.verification_passed else '否'}`",
            f"- **审查轮次**：{len(state.review_runs)} 轮 · **自动修复补丁数**：{len(state.patches)}",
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
            lines.append("- 所有可检测问题已清零。")

        if diff_text.strip():
            lines += ["", "## 自动修复 Diff", "", "```diff", diff_text.rstrip(), "```"]

        lines += ["", "## Agent 协作消息日志", ""]
        for msg in state.messages:
            lines.append(f"{msg.sequence}. `{msg.sender}` → `{msg.recipient}` · **{msg.kind}**")

        state.report_markdown = "\n".join(lines) + "\n"
        state.send(
            "report_agent",
            "workflow",
            "report_generated",
            {
                "ast_valid": ast_ok,
                "initial_issues": len(initial.issues),
                "remaining_issues": len(final.issues),
                "verification_passed": state.verification_passed,
            },
        )
