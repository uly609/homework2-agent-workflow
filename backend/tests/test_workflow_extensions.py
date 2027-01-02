import importlib.util
from pathlib import Path

from app.workflow.agents import ReportAgent
from app.workflow.engine import WorkflowEngine


def test_resume_rollback_stops_failed_proposal(tmp_path):
    code = "import os\n\ndef f():\n    return 1\n"
    checks = (
        "import unittest, target\nclass Check(unittest.TestCase):\n"
        "    def test_contract(self):\n        self.assertTrue(hasattr(target, 'os'))\n"
    )
    paths = {"memory_path": tmp_path / "mem.json", "store_path": tmp_path / "runs.json"}
    paused = WorkflowEngine(**paths, config="strict_manual").run_sync(
        code, workflow_id="manual-rollback", test_code=checks
    )
    assert paused.state.status == "awaiting_approval"
    state = WorkflowEngine(**paths).resume_sync("manual-rollback", approved=True).state
    assert state.status == "completed"
    assert state.node_statuses["fix_agent"] == "rolled_back"
    assert state.current_code == code and not state.patches and not state.pending_patch
    assert len(state.approval_history) == 1 and not state.verification_passed
    assert [r["ok"] for r in state.test_runs] == [True, False]


def test_custom_reporter_survives_resume_when_reinjected(tmp_path):
    class AuditReporter(ReportAgent):
        def run(self, state):
            super().run(state)
            state.report_markdown += f"审批次数：{len(state.approval_history)}\n"

    paths = {"memory_path": tmp_path / "mem.json", "store_path": tmp_path / "runs.json"}
    WorkflowEngine(**paths, config="strict_manual").run_sync(
        "try:\n    pass\nexcept:\n    pass\n", workflow_id="custom-report"
    )
    engine = WorkflowEngine(**paths, reporter=AuditReporter())
    result = engine.resume_sync("custom-report", approved=True)
    assert result.state.report_markdown.endswith("审批次数：1\n")
    assert (
        engine.store.load("custom-report").report_markdown
        == result.state.report_markdown
    )


def test_extra_agent_joins_review_without_engine_changes(tmp_path):
    path = Path(__file__).parents[2] / "examples" / "custom_agent.py"
    spec = importlib.util.spec_from_file_location("custom_agent", path)
    example = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(example)

    engine = WorkflowEngine(
        store_path=tmp_path / "runs.json",
        reviewer=example.ReviewWithTeamRules(tmp_path / "mem.json"),
    )
    state = engine.run_sync(example.SAMPLE).state
    checks = [m for m in state.messages if m.sender == "team_rule_agent"]
    assert [m.payload["lines"] for m in checks] == [[3], [3]]
    assert {p["rule_id"] for p in state.patches} == {"PY002"}
    assert [i.rule_id for i in state.review_runs[-1].issues] == ["TEAM001"]
    assert not state.verification_passed
