from __future__ import annotations

import ast
import asyncio
import concurrent.futures
import difflib
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

from app.code_agent import CodeAgentRequest, CodeReviewAgent
from app.code_agent.memory import ConversationMemory
from app.workflow.agents import FixAgent
from app.workflow.config import WorkflowConfig, load_workflow_config
from app.workflow.lessons import LessonStore
from app.workflow.manifest import build_delivery_manifest
from app.workflow.models import WorkflowState

SKIP_DIRS = {".git", ".venv", "venv", "__pycache__", ".pytest_cache", "node_modules", ".homework2"}


def load_python_workspace(root: Path, max_files: int = 40) -> dict[str, str]:
    base = root.resolve()
    files: dict[str, str] = {}
    for path in sorted(base.rglob("*.py")):
        rel_parts = path.relative_to(base).parts
        if any(part in SKIP_DIRS for part in rel_parts):
            continue
        if path.is_file():
            files[str(path.relative_to(base))] = path.read_text(encoding="utf-8")
            if len(files) >= max_files:
                break
    return files


class MultiFileWorkflowRunner:
    """Isolated multi-file review -> safe fix -> parallel dual-check gate -> rollback & SHA-256 manifest."""

    def __init__(
        self,
        *,
        config: str | Path | WorkflowConfig | None = None,
        lessons_path: Path | None = None,
        respect_lessons: bool = False,
    ) -> None:
        self.config = load_workflow_config(config)
        self.lessons = LessonStore(lessons_path or Path(".homework2/lessons.json"))
        self.respect_lessons = respect_lessons
        self.reviewer = CodeReviewAgent(memory=ConversationMemory(None))
        self.fixer = FixAgent()

    def _run_static_gate(self, files: dict[str, str]) -> dict[str, Any]:
        """Static gate: verify every file parses via AST and recount remaining static issues."""
        t0 = time.monotonic()
        syntax_errors: list[str] = []
        remaining_by_file: dict[str, list[dict[str, Any]]] = {}
        total_issues = 0
        for rel, content in sorted(files.items()):
            if Path(rel).name.startswith("test_"):
                continue
            try:
                ast.parse(content)
            except SyntaxError as exc:
                syntax_errors.append(f"{rel}:{exc.lineno}: {exc.msg}")
                continue
            resp = asyncio.run(self.reviewer.run(CodeAgentRequest(task="review", code=content, session_id=f"mf:{rel}")))
            remaining_by_file[rel] = [i.model_dump(mode="json") for i in resp.issues]
            total_issues += len(resp.issues)
        return {
            "gate": "static_ast_gate",
            "ok": len(syntax_errors) == 0 and total_issues == 0,
            "syntax_errors": syntax_errors,
            "total_issues": total_issues,
            "issues_by_file": remaining_by_file,
            "duration_ms": int((time.monotonic() - t0) * 1000),
        }

    def _run_dynamic_test_gate(self, files: dict[str, str], timeout_sec: float) -> dict[str, Any]:
        """Dynamic gate: write all files into an isolated temp directory and run unittest discover."""
        t0 = time.monotonic()
        has_tests = any(Path(rel).name.startswith("test_") for rel in files)
        if not has_tests:
            return {
                "gate": "dynamic_unittest_gate",
                "executed": False,
                "ok": True,
                "exit_code": 0,
                "duration_ms": 0,
                "stdout": "",
                "stderr": "未检测到 test_*.py 测试文件，跳过动态单测门禁。",
            }
        with tempfile.TemporaryDirectory(prefix="hw2-multifile-") as tmp_dir:
            tmp_root = Path(tmp_dir)
            for rel, content in files.items():
                dest = tmp_root / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(content, encoding="utf-8")
            try:
                proc = subprocess.run(
                    [sys.executable, "-m", "unittest", "discover", "-s", ".", "-p", "test_*.py", "-v"],
                    cwd=tmp_root,
                    capture_output=True,
                    text=True,
                    timeout=timeout_sec,
                    check=False,
                )
                ok = proc.returncode == 0
                exit_code = proc.returncode
                stdout, stderr = proc.stdout[:4000], proc.stderr[:4000]
            except subprocess.TimeoutExpired:
                ok, exit_code, stdout = False, -1, ""
                stderr = f"unittest discover timed out after {timeout_sec}s"
        return {
            "gate": "dynamic_unittest_gate",
            "executed": True,
            "ok": ok,
            "exit_code": exit_code,
            "duration_ms": int((time.monotonic() - t0) * 1000),
            "stdout": stdout,
            "stderr": stderr,
        }

    def run_on_files(self, files: dict[str, str], workflow_id: str | None = None) -> dict[str, Any]:
        if not files:
            raise ValueError("workspace contains no Python files")
        wf_id = workflow_id or f"wf-proj-{uuid.uuid4().hex[:8]}"
        original_files = dict(files)
        current_files = dict(files)

        blocked = self.lessons.blocked_rules() if self.respect_lessons else set()
        effective_rules = tuple(r for r in self.config.auto_fix_rules if r not in blocked)

        # Stage 1 & 2: Multi-file review and safe patch proposals
        initial_issues_by_file: dict[str, list[dict[str, Any]]] = {}
        patches: list[dict[str, Any]] = []
        skipped_by_lessons: list[str] = sorted(set(self.config.auto_fix_rules) & blocked)

        for rel in sorted(current_files):
            if Path(rel).name.startswith("test_"):
                continue
            code = current_files[rel]
            review = asyncio.run(self.reviewer.run(CodeAgentRequest(task="review", code=code, session_id=f"{wf_id}:{rel}")))
            initial_issues_by_file[rel] = [i.model_dump(mode="json") for i in review.issues]
            if not review.issues or not effective_rules:
                continue
            mini_state = WorkflowState(workflow_id=wf_id, original_code=code, current_code=code, review_runs=[review])
            proposal = self.fixer.propose(mini_state, allowed_rules=effective_rules)
            if proposal is not None:
                current_files[rel] = proposal["after"]
                patches.append(
                    {
                        "file": rel,
                        "rules": [e["rule_id"] for e in proposal["entries"]],
                        "lines": proposal["changed_lines"],
                        "diff": proposal["diff"],
                    }
                )

        # Stage 3: Parallel Dual-Check Gate (Static AST Gate || Dynamic Unittest Gate)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            f_static = pool.submit(self._run_static_gate, current_files)
            f_dynamic = pool.submit(self._run_dynamic_test_gate, current_files, self.config.test_timeout_sec)
            static_gate = f_static.result()
            dynamic_gate = f_dynamic.result()

        rolled_back = False
        recorded_lessons: list[dict[str, Any]] = []
        if patches and dynamic_gate["executed"] and not dynamic_gate["ok"] and self.config.rollback_on_test_failure:
            rolled_back = True
            current_files = dict(original_files)
            failed_rules = sorted({r for p in patches for r in p["rules"]})
            for rule_id in failed_rules:
                recorded_lessons.append(
                    self.lessons.record(
                        rule_id=rule_id,
                        reason=f"多文件补丁触发动态单测失败 (exit={dynamic_gate['exit_code']})，已整批原子回滚",
                        source="test_rollback",
                        workflow_id=wf_id,
                    )
                )
            patches = []
            static_gate = self._run_static_gate(current_files)

        verification_passed = (
            len(static_gate["syntax_errors"]) == 0
            and static_gate["total_issues"] == 0
            and dynamic_gate["ok"]
        )

        # Stage 4: Unified diffs & SHA-256 Delivery Manifest
        diffs: dict[str, str] = {}
        for rel in sorted(original_files):
            if original_files[rel] != current_files[rel]:
                diffs[rel] = "".join(
                    difflib.unified_diff(
                        original_files[rel].splitlines(keepends=True),
                        current_files[rel].splitlines(keepends=True),
                        fromfile=f"a/{rel}",
                        tofile=f"b/{rel}",
                    )
                )

        manifest = build_delivery_manifest(
            current_files,
            workflow_id=wf_id,
            verification_passed=verification_passed,
        )

        initial_total = sum(len(v) for v in initial_issues_by_file.values())
        report_lines = [
            f"# HW2 多文件隔离工作流审计报告 (`{wf_id}`)",
            "",
            f"- **扫描文件数**：{len(original_files)}（业务代码 {len(initial_issues_by_file)}，测试 {len(original_files) - len(initial_issues_by_file)}）",
            f"- **问题收敛**：首轮 `{initial_total}` 项 → 终轮 `{static_gate['total_issues']}` 项",
            f"- **并行双门禁汇合**：静态门禁 `{'PASS' if static_gate['ok'] else 'FAIL'}` ∥ 动态单测门禁 `{'PASS' if dynamic_gate['ok'] else 'FAIL'}`（{dynamic_gate['duration_ms']}ms）",
            f"- **整批原子回滚**：`{'是' if rolled_back else '否'}` · **最终验收通过**：`{'是' if verification_passed else '否'}`",
            f"- **交付包 SHA-256**：`{manifest['bundle_sha256'][:16]}...`（共 {manifest['file_count']} 个文件）",
        ]
        if skipped_by_lessons:
            report_lines.append(f"- **经验记忆拦截规则**：已跳过历史上引发回滚的规则 `{', '.join(skipped_by_lessons)}`")
        if diffs:
            report_lines += ["", "## 逐文件修复 Diff", ""]
            for rel, diff_text in diffs.items():
                report_lines += [f"### `{rel}`", "```diff", diff_text.rstrip(), "```"]

        return {
            "workflow_id": wf_id,
            "mode": "multi_file",
            "status": "completed",
            "verification_passed": verification_passed,
            "rolled_back": rolled_back,
            "files_scanned": len(original_files),
            "initial_issue_count": initial_total,
            "final_issue_count": static_gate["total_issues"],
            "skipped_rules_by_lessons": skipped_by_lessons,
            "recorded_lessons": recorded_lessons,
            "patches": patches,
            "diffs": diffs,
            "parallel_gates": {
                "static_gate": static_gate,
                "dynamic_gate": dynamic_gate,
            },
            "manifest": manifest,
            "final_files": current_files,
            "report_markdown": "\n".join(report_lines) + "\n",
        }

    def run_on_directory(self, root: Path, workflow_id: str | None = None) -> dict[str, Any]:
        files = load_python_workspace(root)
        return self.run_on_files(files, workflow_id=workflow_id)
