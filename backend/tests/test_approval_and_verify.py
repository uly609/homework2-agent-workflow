from __future__ import annotations

from app.workflow import WorkflowConfig, WorkflowEngine


def test_manual_approval_pauses_and_resumes_with_approve(tmp_path) -> None:
    code = (
        "def parse_number(value):\n"
        "    try:\n"
        "        return int(value)\n"
        "    except:\n"
        "        return None\n"
    )
    test_code = (
        "import unittest\n"
        "import target\n"
        "class T(unittest.TestCase):\n"
        "    def test_ok(self):\n"
        "        self.assertEqual(target.parse_number('7'), 7)\n"
        "        self.assertIsNone(target.parse_number('x'))\n"
    )
    store = tmp_path / "runs.json"
    engine = WorkflowEngine(memory_path=tmp_path / "mem.json", store_path=store, config="strict_manual")
    paused = engine.run_sync(code, workflow_id="wf-manual-1", test_code=test_code)

    assert paused.state.status == "awaiting_approval"
    assert paused.state.pending_patch is not None
    assert "except Exception:" in paused.state.pending_patch["diff"]
    assert paused.state.current_code == code  # Not mutated before human approval!

    # Resume with a fresh engine instance reading from persisted store
    resumed = WorkflowEngine(memory_path=tmp_path / "mem.json", store_path=store).resume_sync(
        "wf-manual-1", approved=True, feedback="LGTM, approved"
    )
    assert resumed.state.status == "completed"
    assert resumed.state.verification_passed is True
    assert len(resumed.state.patches) == 1
    assert resumed.state.approval_history[0]["approved"] is True
    assert resumed.state.approval_history[0]["feedback"] == "LGTM, approved"
    assert any(r["executed"] and r["ok"] for r in resumed.state.test_runs)


def test_manual_approval_reject_preserves_original_code(tmp_path) -> None:
    code = "try:\n    x = 1\nexcept:\n    x = 0\n"
    store = tmp_path / "runs.json"
    engine = WorkflowEngine(memory_path=tmp_path / "mem.json", store_path=store, config="strict_manual")
    paused = engine.run_sync(code, workflow_id="wf-reject-1")
    assert paused.state.status == "awaiting_approval"

    resumed = WorkflowEngine(memory_path=tmp_path / "mem.json", store_path=store).resume_sync(
        "wf-reject-1", approved=False, feedback="Keep original for manual refactor"
    )
    assert resumed.state.status == "completed"
    assert resumed.state.current_code == code
    assert resumed.state.patches == []
    assert resumed.state.verification_passed is False
    assert resumed.state.approval_history[0]["approved"] is False


def test_verify_agent_auto_rolls_back_patch_that_breaks_tests(tmp_path) -> None:
    code = (
        "import os\n\n"
        "def safe_parse(raw):\n"
        "    try:\n"
        "        return int(raw)\n"
        "    except:\n"
        "        return 0\n"
    )
    # Test intentionally requires `target.os` to exist -> removing unused `import os` breaks test -> triggers rollback!
    test_code = (
        "import unittest\n"
        "import target\n"
        "class T(unittest.TestCase):\n"
        "    def test_requires_os(self):\n"
        "        self.assertTrue(hasattr(target, 'os'))\n"
    )
    cfg = WorkflowConfig(name="auto-rollback", approval_policy="auto", rollback_on_test_failure=True)
    engine = WorkflowEngine(memory_path=tmp_path / "mem.json", store_path=tmp_path / "runs.json", config=cfg)
    result = engine.run_sync(code, workflow_id="wf-rollback", test_code=test_code)
    state = result.state

    assert state.status == "completed"
    assert state.current_code == code  # Rolled back to original!
    assert state.patches == []
    assert state.node_statuses["fix_agent"] == "rolled_back"
    assert any(m.kind == "patch_rolled_back_test_failure" for m in state.messages)
    assert state.verification_passed is False
