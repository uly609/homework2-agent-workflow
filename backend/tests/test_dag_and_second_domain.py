from __future__ import annotations

import json
import threading
import urllib.request
from pathlib import Path

import pytest
from app.code_agent.tools import analyze_python
from app.workflow import (
    ConditionalStage,
    ParallelStageGroup,
    WorkflowConfig,
    WorkflowEngine,
    build_default_registry,
    build_doc_audit_engine,
)
from app.workflow.models import WorkflowState


def test_parallel_stage_group_executes_concurrently_and_merges_receipts(tmp_path: Path) -> None:
    executed: list[str] = []

    async def gate_a(state: WorkflowState) -> None:
        executed.append("gate_a")
        state.node_statuses["gate_a"] = "passed"

    async def gate_b(state: WorkflowState) -> None:
        executed.append("gate_b")
        state.node_statuses["gate_b"] = "passed"

    registry = build_default_registry()
    registry.register("parallel_gates", ParallelStageGroup("parallel_gates", {"gate_a": gate_a, "gate_b": gate_b}))

    cfg = WorkflowConfig(
        name="par_cfg",
        stages=("review", "parallel_gates", "fix", "verify", "report"),
    )
    engine = WorkflowEngine(
        memory_path=tmp_path / "m.json",
        store_path=tmp_path / "r.db",
        config=cfg,
        registry=registry,
    )
    res = engine.run_sync("def f(x):\n    return x + 1\n", workflow_id="par-1")
    assert set(executed) == {"gate_a", "gate_b"}
    assert res.state.node_statuses["parallel_gates"] == "passed"
    assert any(m.kind == "parallel_group_completed" for m in res.state.messages)


def test_parallel_stage_group_blocks_fix_if_any_member_blocks(tmp_path: Path) -> None:
    def blocker(state: WorkflowState) -> None:
        state.node_statuses["blocker"] = "blocked"

    def ok_gate(state: WorkflowState) -> None:
        state.node_statuses["ok_gate"] = "passed"

    registry = build_default_registry()
    registry.register("par_block", ParallelStageGroup("par_block", {"blocker": blocker, "ok_gate": ok_gate}))
    cfg = WorkflowConfig(name="par_block_cfg", stages=("review", "par_block", "fix", "verify", "report"))
    engine = WorkflowEngine(memory_path=tmp_path / "m.json", store_path=tmp_path / "r.db", config=cfg, registry=registry)
    res = engine.run_sync("try:\n    int('1')\nexcept:\n    pass\n", workflow_id="par-blk")
    assert res.state.node_statuses["par_block"] == "blocked"
    assert res.state.node_statuses["fix_agent"] == "skipped"
    assert res.state.patches == []


@pytest.mark.parametrize(
    ("when", "code", "expect_skipped"),
    [
        ("has_errors", "def f(s):\n    return eval(s)\n", False),
        ("has_errors", "def f(x):\n    return x + 1\n", True),
        ("has_issues", "import os\nx = 1\n", False),
        ("has_issues", "x = 1\n", True),
        ("no_issues", "x = 1\n", False),
        ("no_issues", "import os\nx = 1\n", True),
    ],
)
def test_conditional_stage_presets(tmp_path: Path, when: str, code: str, expect_skipped: bool) -> None:
    ran = {"hit": False}

    def custom_action(state: WorkflowState) -> None:
        ran["hit"] = True
        state.send("cond_stage", "workflow", "cond_ran", {})

    registry = build_default_registry()
    registry.register("cond_stage", ConditionalStage("cond_stage", custom_action, when=when))
    cfg = WorkflowConfig(name="cond_cfg", stages=("review", "cond_stage", "report"))
    engine = WorkflowEngine(memory_path=tmp_path / "m.json", store_path=tmp_path / "r.db", config=cfg, registry=registry)
    res = engine.run_sync(code, workflow_id=f"cond-{when}-{expect_skipped}")
    assert ran["hit"] is (not expect_skipped)
    if expect_skipped:
        assert res.state.node_statuses["cond_stage"] == "skipped"
    else:
        assert res.state.node_statuses["cond_stage"] == "passed"


def test_second_domain_doc_audit_auto_fixes_and_verifies(tmp_path: Path) -> None:
    doc = (
        "# API 文档\n\n"
        "参考：http://example.org/api\n"
        "本地：http://127.0.0.1:8770\n\n"
        "```\n"
        "hello\n"
        "```\n"
    )
    engine = build_doc_audit_engine(store_path=tmp_path / "doc.db")
    res = engine.run_sync(doc, workflow_id="doc-1")
    assert res.state.status == "completed"
    assert res.state.verification_passed is True
    assert "https://example.org/api" in res.state.current_code
    assert "http://127.0.0.1:8770" in res.state.current_code
    assert "```text" in res.state.current_code
    assert len(res.state.patches) == 2


def test_second_domain_doc_audit_leaves_todo_for_human_and_supports_manual_approval(tmp_path: Path) -> None:
    doc = "# 规格\n\nTODO: 补充错误码\n外链：http://spec.example.org\n"
    engine = build_doc_audit_engine(store_path=tmp_path / "doc.db", approval_policy="manual")
    paused = engine.run_sync(doc, workflow_id="doc-manual")
    assert paused.state.status == "awaiting_approval"
    assert paused.state.pending_patch is not None

    done = engine.resume_sync("doc-manual", approved=True, feedback="ok")
    assert done.state.status == "completed"
    assert "https://spec.example.org" in done.state.current_code
    # DOC003 (TODO) remains unresolved, so verification_passed must be False
    assert done.state.verification_passed is False
    assert any(i.rule_id == "DOC003" for i in done.final_review.issues)


@pytest.mark.parametrize(
    ("code", "expected_rule"),
    [
        ("def f(:", "PY001"),
        ("try:\n    x = 1\nexcept:\n    pass\n", "PY002"),
        ("def f(a=[]):\n    return a\n", "PY003"),
        ("eval('1')", "PY004"),
        ("x = 1 / 0\n", "PY005"),
        ("assert (True, 'msg')\n", "PY006"),
        ("x = 1 is 2\n", "PY007"),
        ("def f(a,b,c,d,e,f,g,h):\n    return 1 if a else 2 if b else 3 if c else 4 if d else 5 if e else 6 if f else 7 if g else 8 if h else 0\n", "PY008"),
        ("import os\nos.system('ls')\n", "PY009"),
        ("API_KEY = 'sk-secret-123456'\nprint(API_KEY)\n", "PY010"),
        ("import json\nx = 1\n", "PY011"),
        ("def f(x):\n    return x == None\n", "PY012"),
        ("def f(p):\n    fh = open(p)\n    return fh.read()\n", "PY013"),
        ("try:\n    int('a')\nexcept ValueError:\n    pass\n", "PY014"),
    ],
)
def test_unified_py001_to_py014_rule_matrix(code: str, expected_rule: str) -> None:
    res = analyze_python({"code": code})
    assert res.success is True
    assert expected_rule in {item["rule_id"] for item in res.data["issues"]}


@pytest.mark.parametrize(
    ("code", "expected_fragment"),
    [
        ("try:\n    int('1')\nexcept:\n    return_val = 0\n", "except Exception:"),
        ("assert (1 > 0, 'bad')\n", "assert 1 > 0, 'bad'"),
        ("import json\nx = 1\n", "x = 1"),
        ("def f(x):\n    return x != None\n", "is not None"),
    ],
)
def test_autofix_four_safe_rules_matrix(tmp_path: Path, code: str, expected_fragment: str) -> None:
    engine = WorkflowEngine(
        memory_path=tmp_path / "m.json",
        store_path=tmp_path / "r.db",
        config="declarative_audit",
    )
    res = engine.run_sync(code)
    assert res.state.status == "completed"
    assert len(res.state.patches) >= 1
    assert expected_fragment in res.state.current_code


def test_web_workbench_events_replay_and_preset(tmp_path: Path) -> None:
    import sys

    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root / "scripts"))
    import workflow_web

    server = workflow_web.create_server("127.0.0.1", 0, store_path=tmp_path / "web.db")
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        req = urllib.request.Request(
            base + "/api/runs",
            data=json.dumps(
                {
                    "workflow_id": "web-ev-1",
                    "preset": "declarative_audit",
                    "code": "def f(x):\n    return x == None\n",
                }
            ).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req) as resp:
            data = json.loads(resp.read().decode())
            assert data["verification_passed"] is True
            assert data["node_statuses"]["security_gate"] == "passed"

        with urllib.request.urlopen(base + "/api/runs/web-ev-1/events") as resp:
            ev_data = json.loads(resp.read().decode())
            assert ev_data["workflow_id"] == "web-ev-1"
            assert len(ev_data["events"]) >= 5
            assert ev_data["events"][-1]["kind"] == "workflow_completed"
    finally:
        server.shutdown()
        server.server_close()
