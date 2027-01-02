from __future__ import annotations

import argparse
import json
import sys
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.workflow import (  # noqa: E402
    LessonStore,
    MultiFileWorkflowRunner,
    PRESET_CONFIGS,
    WorkflowConfig,
    WorkflowEngine,
    WorkflowRunStore,
)

STATIC_DIR = Path(__file__).resolve().parent

DEMO_SCENARIOS: dict[str, dict[str, Any]] = {
    "auto_clean": {
        "title": "场景 1：裸 except 自动修复 + 子进程单测验真",
        "approval_policy": "auto",
        "code": (
            "def parse_number(value):\n"
            "    try:\n"
            "        return int(value)\n"
            "    except:\n"
            "        return None\n"
        ),
        "test_code": (
            "import unittest\n"
            "import target\n\n"
            "class TestParseNumber(unittest.TestCase):\n"
            "    def test_valid(self):\n"
            "        self.assertEqual(target.parse_number('42'), 42)\n"
            "    def test_invalid(self):\n"
            "        self.assertIsNone(target.parse_number('abc'))\n"
        ),
    },
    "manual_gate": {
        "title": "场景 2：混合风险 + 人工审批门（暂停审 Diff 后放行）",
        "approval_policy": "manual",
        "code": (
            "import os\n\n"
            "def parse_and_eval(items=[], raw='1+1'):\n"
            "    try:\n"
            "        items.append(eval(raw))\n"
            "        return items\n"
            "    except:\n"
            "        return []\n"
        ),
        "test_code": (
            "import unittest\n"
            "import target\n\n"
            "class TestEval(unittest.TestCase):\n"
            "    def test_basic(self):\n"
            "        self.assertEqual(target.parse_and_eval([], '2+3'), [5])\n"
        ),
    },
    "rollback_demo": {
        "title": "场景 3：测试失败自动回滚保护演示",
        "approval_policy": "auto",
        "code": (
            "import os\n\n"
            "def safe_parse(raw):\n"
            "    try:\n"
            "        return int(raw)\n"
            "    except:\n"
            "        return 0\n"
        ),
        "test_code": (
            "import unittest\n"
            "import target\n\n"
            "class TestStrictContract(unittest.TestCase):\n"
            "    def test_requires_os_attribute(self):\n"
            "        # 刻意要求 target.os 存在，用于演示补丁删除 import os 后触发测试失败并自动回滚\n"
            "        self.assertTrue(hasattr(target, 'os'))\n"
        ),
    },
}


def make_handler(store_path: Path):
    lessons_path = store_path.parent / "lessons.json"

    class WorkflowHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            del format, args

        def _send_json(self, status: int, payload: Any) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_static(self, filename: str, content_type: str) -> None:
            file_path = STATIC_DIR / filename
            if not file_path.exists():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            body = file_path.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            return json.loads(raw.decode("utf-8"))

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if parsed.path in {"/", "/index.html"}:
                self._send_static("workflow.html", "text/html; charset=utf-8")
                return
            if parsed.path == "/workflow.js":
                self._send_static("workflow.js", "application/javascript; charset=utf-8")
                return
            if parsed.path == "/api/scenarios":
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "scenarios": DEMO_SCENARIOS,
                        "presets": {k: v.to_dict() for k, v in PRESET_CONFIGS.items()},
                    },
                )
                return
            if parsed.path == "/api/runs":
                store = WorkflowRunStore(store_path)
                self._send_json(HTTPStatus.OK, {"runs": store.list_summaries()})
                return
            if parsed.path == "/api/lessons":
                store = LessonStore(lessons_path)
                self._send_json(
                    HTTPStatus.OK,
                    {"lessons": store.list_lessons(), "blocked_rules": sorted(store.blocked_rules())},
                )
                return
            if parsed.path.startswith("/api/runs/") and parsed.path.endswith("/events"):
                run_id = parsed.path.removeprefix("/api/runs/").removesuffix("/events").strip("/")
                events = WorkflowRunStore(store_path).list_events(run_id)
                if not events:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": f"events not found: {run_id}"})
                    return
                self._send_json(HTTPStatus.OK, {"workflow_id": run_id, "events": events})
                return
            if parsed.path.startswith("/api/runs/"):
                run_id = parsed.path.removeprefix("/api/runs/").strip("/")
                state = WorkflowRunStore(store_path).load(run_id)
                if state is None:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": f"run not found: {run_id}"})
                    return
                self._send_json(HTTPStatus.OK, state.to_dict())
                return
            self.send_error(HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            try:
                body = self._read_json()
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"invalid JSON: {exc}"})
                return

            if parsed.path == "/api/workspace-demo":
                respect = bool(body.get("respect_lessons", False))
                demo_dir = ROOT / "examples" / "mini_ledger"
                runner = MultiFileWorkflowRunner(lessons_path=lessons_path, respect_lessons=respect)
                summary = runner.run_on_directory(demo_dir, workflow_id=body.get("workflow_id") or None)
                self._send_json(HTTPStatus.OK, summary)
                return

            if parsed.path == "/api/lessons/clear":
                LessonStore(lessons_path).clear()
                self._send_json(HTTPStatus.OK, {"ok": True, "lessons": [], "blocked_rules": []})
                return

            if parsed.path == "/api/runs":
                code = str(body.get("code") or "")
                if not code.strip():
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "code must not be empty"})
                    return
                test_code = body.get("test_code")
                preset_name = str(body.get("preset") or "").strip()
                raw_approval = body.get("approval_policy")
                raw_rounds = body.get("max_rounds")
                try:
                    parsed_rounds = int(raw_rounds) if raw_rounds is not None else None
                except (TypeError, ValueError):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "max_rounds must be an integer"})
                    return
                if preset_name and preset_name in PRESET_CONFIGS:
                    base_cfg = PRESET_CONFIGS[preset_name]
                    approval = str(raw_approval) if raw_approval in {"auto", "manual"} else base_cfg.approval_policy
                    max_rounds = max(1, min(5, parsed_rounds)) if parsed_rounds is not None else base_cfg.max_rounds
                    cfg = WorkflowConfig(
                        name=base_cfg.name,
                        approval_policy=approval,
                        max_rounds=max_rounds,
                        auto_fix_rules=base_cfg.auto_fix_rules,
                        run_tests=base_cfg.run_tests,
                        test_timeout_sec=base_cfg.test_timeout_sec,
                        rollback_on_test_failure=base_cfg.rollback_on_test_failure,
                        rollback_on_static_regression=base_cfg.rollback_on_static_regression,
                        stages=base_cfg.stages,
                    )
                else:
                    approval = str(raw_approval) if raw_approval in {"auto", "manual"} else "auto"
                    max_rounds = max(1, min(5, parsed_rounds if parsed_rounds is not None else 2))
                    cfg = WorkflowConfig(
                        name=f"web-{approval}",
                        approval_policy=approval,
                        max_rounds=max_rounds,
                    )
                engine = WorkflowEngine(store_path=store_path, config=cfg)
                result = engine.run_sync(code, workflow_id=body.get("workflow_id") or None, test_code=test_code)
                self._send_json(HTTPStatus.OK, result.to_dict())
                return

            if parsed.path.startswith("/api/runs/") and parsed.path.endswith("/decision"):
                run_id = parsed.path.removeprefix("/api/runs/").removesuffix("/decision").strip("/")
                approved = bool(body.get("approved", True))
                feedback = str(body.get("feedback") or "")
                engine = WorkflowEngine(store_path=store_path)
                try:
                    result = engine.resume_sync(run_id, approved=approved, feedback=feedback)
                except (KeyError, ValueError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                self._send_json(HTTPStatus.OK, result.to_dict())
                return

            self.send_error(HTTPStatus.NOT_FOUND)

    return WorkflowHandler


def create_server(host: str = "127.0.0.1", port: int = 8770, store_path: Path | None = None) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), make_handler(store_path or Path(".homework2/runs.json")))


def main() -> int:
    parser = argparse.ArgumentParser(description="HW2 Multi-Agent Workflow Local Web Workbench")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8770)
    parser.add_argument("--store", type=Path, default=Path(".homework2/runs.json"))
    parser.add_argument("--open-browser", action="store_true")
    args = parser.parse_args()

    server = create_server(args.host, args.port, args.store)
    actual_port = server.server_address[1]
    url = f"http://{args.host}:{actual_port}"
    print(f"HW2 Workflow Workbench running at {url} (Ctrl+C to stop)")
    if args.open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
