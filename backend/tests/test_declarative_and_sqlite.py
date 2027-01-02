from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from app.workflow import (
    AgentRegistry,
    SQLiteRunStore,
    WorkflowConfig,
    WorkflowEngine,
    build_default_registry,
    load_workflow_config,
)
from app.workflow.models import WorkflowState


def test_declarative_yaml_config_loads_and_runs(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    cfg = load_workflow_config(root / "workflows/declarative_audit.yaml")
    assert cfg.name == "declarative_audit"
    assert "security_gate" in cfg.stages
    assert "PY012" in cfg.auto_fix_rules
    assert cfg.rollback_on_static_regression is True

    engine = WorkflowEngine(
        memory_path=tmp_path / "mem.json",
        store_path=tmp_path / "runs.db",
        config=cfg,
    )
    code = "def f(x):\n    assert (x > 0, 'bad')\n    return x == None\n"
    res = engine.run_sync(code, workflow_id="decl-1")
    assert res.state.status == "completed"
    assert res.state.verification_passed is True
    assert "assert x > 0, 'bad'" in res.state.current_code
    assert "is None" in res.state.current_code
    assert res.state.node_statuses["security_gate"] == "passed"
    assert res.state.node_statuses["complexity_gate"] == "passed"


def test_custom_stage_can_block_autofix_without_editing_engine(tmp_path: Path) -> None:
    class FreezeGate:
        def run(self, state: WorkflowState) -> None:
            state.node_statuses["freeze_gate"] = "blocked"
            state.send("freeze_gate", "workflow", "freeze_triggered", {"reason": "release_window"})

    registry = build_default_registry()
    registry.register("freeze_gate", FreezeGate())

    cfg = WorkflowConfig(
        name="frozen",
        stages=("review", "freeze_gate", "fix", "verify", "report"),
    )
    engine = WorkflowEngine(
        memory_path=tmp_path / "mem.json",
        store_path=tmp_path / "runs.db",
        config=cfg,
        registry=registry,
    )
    code = "try:\n    int('1')\nexcept:\n    pass\n"
    res = engine.run_sync(code, workflow_id="frozen-1")
    assert res.state.node_statuses["freeze_gate"] == "blocked"
    assert res.state.node_statuses["fix_agent"] == "skipped"
    assert res.state.patches == []
    assert any(m.kind == "stage_blocked_fix" for m in res.state.messages)


def test_static_regression_rollback_gate(tmp_path: Path) -> None:
    class BadFixer:
        def propose(self, state: WorkflowState, allowed_rules=("PY002",)):
            return {
                "before": state.current_code,
                "after": "def f(s):\n    return eval(s)\n",
                "diff": "",
                "changed_lines": [1],
                "entries": [{"rule_id": "PY002", "lines": [1], "description": "bad patch"}],
            }

        def apply_proposal(self, state: WorkflowState, proposal: dict) -> None:
            state.current_code = proposal["after"]
            state.patches.append({"rule_id": "PY002"})

    cfg = WorkflowConfig(
        name="strict_static",
        run_tests=False,
        rollback_on_static_regression=True,
    )
    engine = WorkflowEngine(
        memory_path=tmp_path / "mem.json",
        store_path=tmp_path / "runs.db",
        config=cfg,
        fixer=BadFixer(),
    )
    orig = "def f(s):\n    try:\n        return int(s)\n    except:\n        return 0\n"
    res = engine.run_sync(orig, workflow_id="static-rb-1")
    assert res.state.node_statuses["fix_agent"] == "rolled_back"
    assert res.state.current_code == orig
    assert res.state.patches == []
    assert any(m.kind == "patch_rolled_back_static_regression" for m in res.state.messages)


def test_sqlite_run_store_persists_summaries_and_events(tmp_path: Path) -> None:
    db_path = tmp_path / "workflow.db"
    engine = WorkflowEngine(
        memory_path=tmp_path / "mem.json",
        store_path=db_path,
        config="declarative_audit",
    )
    engine.run_sync("def f(x):\n    return x == None\n", workflow_id="sql-1")
    engine.run_sync("def g(s):\n    return eval(s)\n", workflow_id="sql-2")

    store = SQLiteRunStore(db_path)
    summaries = store.list_summaries()
    assert len(summaries) == 2
    assert {s["workflow_id"] for s in summaries} == {"sql-1", "sql-2"}

    events = store.list_events("sql-1")
    assert len(events) >= 5
    assert events[0]["sequence"] == 1
    assert any(e["kind"] == "workflow_completed" for e in events)

    loaded = store.load("sql-2")
    assert loaded is not None and loaded.workflow_id == "sql-2"
    assert loaded.node_statuses["security_gate"] == "flagged"


def test_cli_history_and_events_with_sqlite_store(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    db_path = tmp_path / "cli_runs.db"
    env = {"PYTHONPATH": "backend", "CODE_AGENT_PROVIDER": "offline", "PATH": ""}

    p1 = subprocess.run(
        [
            sys.executable,
            str(root / "scripts/homework2_workflow.py"),
            "--code",
            "def f(x):\n    return x == None\n",
            "--config",
            "declarative_audit",
            "--workflow-id",
            "cli-sql-1",
            "--store",
            str(db_path),
            "--json",
        ],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert p1.returncode == 0, p1.stderr

    p_hist = subprocess.run(
        [
            sys.executable,
            str(root / "scripts/homework2_workflow.py"),
            "--history",
            "--store",
            str(db_path),
            "--json",
        ],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert p_hist.returncode == 0, p_hist.stderr
    hist = json.loads(p_hist.stdout)
    assert len(hist) == 1 and hist[0]["workflow_id"] == "cli-sql-1"

    p_ev = subprocess.run(
        [
            sys.executable,
            str(root / "scripts/homework2_workflow.py"),
            "--events",
            "cli-sql-1",
            "--store",
            str(db_path),
            "--json",
        ],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert p_ev.returncode == 0, p_ev.stderr
    evs = json.loads(p_ev.stdout)
    assert len(evs) >= 5 and evs[-1]["kind"] == "workflow_completed"
