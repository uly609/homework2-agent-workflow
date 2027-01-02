from __future__ import annotations

import json
import subprocess
import sys
import threading
from pathlib import Path
from urllib import request

from app.workflow import LessonStore, MultiFileWorkflowRunner, verify_delivery_manifest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import workflow_web  # noqa: E402


def test_multifile_mini_ledger_passes_parallel_gates_and_leaves_host_untouched(tmp_path) -> None:
    demo_dir = ROOT / "examples" / "mini_ledger"
    before_ledger = (demo_dir / "ledger.py").read_text(encoding="utf-8")

    runner = MultiFileWorkflowRunner(lessons_path=tmp_path / "lessons.json")
    summary = runner.run_on_directory(demo_dir, workflow_id="wf-ledger-1")

    assert summary["verification_passed"] is True
    assert summary["rolled_back"] is False
    assert summary["initial_issue_count"] == 3
    assert summary["final_issue_count"] == 0
    assert summary["parallel_gates"]["static_gate"]["ok"] is True
    assert summary["parallel_gates"]["dynamic_gate"]["executed"] is True
    assert summary["parallel_gates"]["dynamic_gate"]["ok"] is True
    assert set(summary["diffs"].keys()) == {"ledger.py", "service.py"}

    # Verify SHA-256 manifest matches delivered files
    ok, errors = verify_delivery_manifest(summary["final_files"], summary["manifest"])
    assert ok is True and errors == []

    # Original example directory on disk must remain 100% untouched
    assert (demo_dir / "ledger.py").read_text(encoding="utf-8") == before_ledger


def test_multifile_rollback_records_lesson_and_next_run_skips_risky_rule(tmp_path) -> None:
    lessons_path = tmp_path / "lessons.json"
    files = {
        "mod.py": "import os\n\ndef f(x):\n    try:\n        return int(x)\n    except:\n        return 0\n",
        "test_mod.py": (
            "import unittest\n"
            "import mod\n"
            "class T(unittest.TestCase):\n"
            "    def test_requires_os(self):\n"
            "        self.assertTrue(hasattr(mod, 'os'))\n"
        ),
    }

    # First run: removing `import os` breaks test_requires_os -> full atomic rollback + lesson recorded
    r1 = MultiFileWorkflowRunner(lessons_path=lessons_path, respect_lessons=False).run_on_files(files, "wf-rb-1")
    assert r1["rolled_back"] is True
    assert r1["verification_passed"] is False
    assert r1["final_files"]["mod.py"] == files["mod.py"]
    assert "PY011" in LessonStore(lessons_path).blocked_rules()

    # Second run with respect_lessons=True skips previously rolled-back rules
    r2 = MultiFileWorkflowRunner(lessons_path=lessons_path, respect_lessons=True).run_on_files(files, "wf-rb-2")
    assert "PY011" in r2["skipped_rules_by_lessons"]
    assert r2["rolled_back"] is False


def test_cli_dir_mode_and_web_workspace_endpoint(tmp_path) -> None:
    script = ROOT / "scripts" / "homework2_workflow.py"
    env = {"PYTHONPATH": str(ROOT / "backend")}
    proc = subprocess.run(
        [
            sys.executable,
            str(script),
            "--dir",
            str(ROOT / "examples" / "mini_ledger"),
            "--lessons",
            str(tmp_path / "cli-lessons.json"),
            "--json",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    payload = json.loads(proc.stdout)
    assert payload["verification_passed"] is True
    assert payload["manifest"]["file_count"] == 3

    # Web API /api/workspace-demo and /api/lessons
    server = workflow_web.create_server("127.0.0.1", 0, store_path=tmp_path / "runs.json")
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        req = request.Request(
            f"http://127.0.0.1:{port}/api/workspace-demo",
            data=json.dumps({"respect_lessons": True}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            assert resp.status == 200
            assert data["verification_passed"] is True
            assert data["manifest"]["file_count"] == 3
    finally:
        server.shutdown()
        server.server_close()
