from __future__ import annotations

import json
import sys
import threading
from pathlib import Path
from urllib import request

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import workflow_web  # noqa: E402


def _http_json(url: str, payload: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = request.Request(url, data=data, headers={"Content-Type": "application/json"} if data else {}, method="POST" if data else "GET")
    with request.urlopen(req, timeout=10) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def test_web_workbench_end_to_end_auto_and_manual_approval(tmp_path) -> None:
    server = workflow_web.create_server("127.0.0.1", 0, store_path=tmp_path / "web-runs.json")
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    try:
        # 1) HTML & scenarios load cleanly
        with request.urlopen(f"{base}/", timeout=5) as resp:
            assert resp.status == 200
            assert "HW2" in resp.read().decode("utf-8")

        status, sc = _http_json(f"{base}/api/scenarios")
        assert status == 200
        assert "auto_clean" in sc["scenarios"]
        assert "manual_gate" in sc["scenarios"]

        # 2) Manual approval flow via HTTP API
        status, run = _http_json(
            f"{base}/api/runs",
            {
                "code": sc["scenarios"]["auto_clean"]["code"],
                "test_code": sc["scenarios"]["auto_clean"]["test_code"],
                "approval_policy": "manual",
                "max_rounds": 2,
            },
        )
        assert status == 200
        assert run["status"] == "awaiting_approval"
        run_id = run["workflow_id"]

        # 3) Approve pending patch and complete verification
        status, done = _http_json(f"{base}/api/runs/{run_id}/decision", {"approved": True, "feedback": "Web approved"})
        assert status == 200
        assert done["status"] == "completed"
        assert done["verification_passed"] is True
        assert "Web approved" in done["report_markdown"]

        # 4) Run list contains the completed run
        status, listed = _http_json(f"{base}/api/runs")
        assert status == 200
        assert any(item["workflow_id"] == run_id for item in listed["runs"])
    finally:
        server.shutdown()
        server.server_close()
