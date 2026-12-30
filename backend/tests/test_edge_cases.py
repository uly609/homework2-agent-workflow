from __future__ import annotations

import pytest

from app.workflow import WorkflowConfig, WorkflowEngine


def test_syntax_error_code_completes_without_crashing(tmp_path) -> None:
    engine = WorkflowEngine(memory_path=tmp_path / "mem.json", store_path=tmp_path / "runs.json")
    result = engine.run_sync("def broken(:\n    pass\n", workflow_id="wf-syntax")
    state = result.state

    assert state.status == "completed"
    assert len(state.review_runs) == 1
    assert state.review_runs[0].issues[0].rule_id == "PY001"
    assert state.patches == []
    assert state.verification_passed is False


def test_verify_agent_handles_subprocess_timeout_cleanly(tmp_path) -> None:
    code = "def slow():\n    try:\n        return 1\n    except:\n        return 0\n"
    infinite_test = (
        "import time, unittest\n"
        "class SlowTest(unittest.TestCase):\n"
        "    def test_hang(self):\n"
        "        time.sleep(5)\n"
    )
    cfg = WorkflowConfig(name="short-timeout", approval_policy="auto", test_timeout_sec=0.4, rollback_on_test_failure=True)
    engine = WorkflowEngine(memory_path=tmp_path / "mem.json", store_path=tmp_path / "runs.json", config=cfg)
    result = engine.run_sync(code, workflow_id="wf-timeout", test_code=infinite_test)
    state = result.state

    assert state.status == "completed"
    assert any("timed out" in r["stderr"] for r in state.test_runs)
    assert state.current_code == code
    assert state.node_statuses["fix_agent"] == "rolled_back"


def test_resume_unknown_or_completed_run_raises_clear_errors(tmp_path) -> None:
    store_path = tmp_path / "runs.json"
    engine = WorkflowEngine(memory_path=tmp_path / "mem.json", store_path=store_path)
    engine.run_sync("x = 1\n", workflow_id="wf-done")

    with pytest.raises(KeyError):
        engine.resume_sync("wf-does-not-exist", approved=True)

    with pytest.raises(ValueError, match="not awaiting approval"):
        engine.resume_sync("wf-done", approved=True)


def test_review_only_preset_never_applies_patches(tmp_path) -> None:
    code = "try:\n    x = 1\nexcept:\n    x = 0\n"
    engine = WorkflowEngine(memory_path=tmp_path / "mem.json", store_path=tmp_path / "runs.json", config="review_only")
    result = engine.run_sync(code, workflow_id="wf-review-only")
    assert result.state.patches == []
    assert result.state.current_code == code
    assert len(result.state.review_runs) == 1
