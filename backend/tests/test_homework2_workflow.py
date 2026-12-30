from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from app.workflow import WorkflowEngine


def test_workflow_fixes_bare_except_and_passes_reverify(tmp_path) -> None:
    code = (
        "def parse_number(value):\n"
        "    try:\n"
        "        return int(value)\n"
        "    except:\n"
        "        return None\n"
    )
    engine = WorkflowEngine(memory_path=tmp_path / "mem.json")
    result = engine.run_sync(code, workflow_id="wf-bare-except")
    state = result.state

    assert state.status == "completed"
    assert len(state.review_runs) == 2
    assert len(state.review_runs[0].issues) == 1
    assert len(state.review_runs[1].issues) == 0
    assert len(state.patches) == 1
    assert state.patches[0]["rule_id"] == "PY002"
    assert "except Exception:" in state.current_code
    assert state.verification_passed is True
    assert "HW2 Multi-Agent Workflow Audit Report" in state.report_markdown


def test_workflow_skips_fix_on_clean_code(tmp_path) -> None:
    code = "def add(a: int, b: int) -> int:\n    return a + b\n"
    engine = WorkflowEngine(memory_path=tmp_path / "mem.json")
    result = engine.run_sync(code, workflow_id="wf-clean")
    state = result.state

    assert state.status == "completed"
    assert len(state.review_runs) == 1
    assert state.patches == []
    assert state.verification_passed is True
    assert any(m.kind == "fix_skipped" for m in state.messages)
    assert any(m.kind == "report_generated" for m in state.messages)


def test_workflow_fixes_py002_and_py007_while_leaving_risky_rules_for_human(tmp_path) -> None:
    code = (
        "import os\n"
        "\n"
        "def run_expr(items=[], raw='1+1'):\n"
        "    try:\n"
        "        items.append(eval(raw))\n"
        "        return items\n"
        "    except:\n"
        "        return []\n"
    )
    engine = WorkflowEngine(memory_path=tmp_path / "mem.json")
    result = engine.run_sync(code, workflow_id="wf-mixed")
    state = result.state

    initial_rules = {i.rule_id for i in state.review_runs[0].issues}
    final_rules = {i.rule_id for i in state.review_runs[-1].issues}
    assert {"PY002", "PY003", "PY004", "PY007"}.issubset(initial_rules)
    assert "PY002" not in final_rules
    assert "PY007" not in final_rules
    assert {"PY003", "PY004"}.issubset(final_rules)
    assert state.verification_passed is False
    assert {p["rule_id"] for p in state.patches} == {"PY002", "PY007"}


def test_workflow_preserves_unfixable_code_without_second_review(tmp_path) -> None:
    code = "def dangerous(x):\n    return eval(x)\n"
    engine = WorkflowEngine(memory_path=tmp_path / "mem.json")
    result = engine.run_sync(code, workflow_id="wf-eval-only")
    state = result.state

    assert len(state.review_runs) == 1
    assert state.patches == []
    assert state.current_code == code
    assert state.verification_passed is False


def test_workflow_rejects_empty_code(tmp_path) -> None:
    engine = WorkflowEngine(memory_path=tmp_path / "mem.json")
    with pytest.raises(ValueError, match="empty"):
        engine.run_sync("   \n  ")


def test_workflow_message_sequence_is_strictly_monotonic(tmp_path) -> None:
    code = "try:\n    x = 1\nexcept:\n    x = 0\n"
    result = WorkflowEngine(memory_path=tmp_path / "mem.json").run_sync(code, workflow_id="wf-seq")
    seqs = [m.sequence for m in result.state.messages]
    assert seqs == list(range(1, len(seqs) + 1))
    assert result.state.messages[-1].kind == "workflow_completed"
    assert set(result.to_dict().keys()) >= {
        "workflow_id",
        "status",
        "rounds_executed",
        "verification_passed",
        "original_code",
        "final_code",
        "patches",
        "review_runs",
        "report_markdown",
        "messages",
    }


def test_cli_markdown_json_and_missing_file(tmp_path) -> None:
    repo_root = Path(__file__).resolve().parents[2]
    script = repo_root / "scripts" / "homework2_workflow.py"
    env = {"PYTHONPATH": str(repo_root / "backend")}

    out_md = tmp_path / "wf-report.md"
    proc_md = subprocess.run(
        [
            sys.executable,
            str(script),
            "--file",
            str(repo_root / "examples" / "multi_issue_example.py"),
            "--format",
            "markdown",
            "--output",
            str(out_md),
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_md.returncode == 0
    assert out_md.exists()
    md_text = out_md.read_text(encoding="utf-8")
    assert "自动修复 Diff" in md_text
    assert "PY004" in md_text

    proc_json = subprocess.run(
        [
            sys.executable,
            str(script),
            "--file",
            str(repo_root / "examples" / "unsafe_example.py"),
            "--json",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_json.returncode == 0
    payload = json.loads(proc_json.stdout)
    assert payload["verification_passed"] is True
    assert payload["status"] == "completed"

    proc_err = subprocess.run(
        [sys.executable, str(script), "--file", str(tmp_path / "missing.py")],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_err.returncode == 2
    assert "file not found" in proc_err.stderr.lower()
