from __future__ import annotations

import argparse
import difflib
import json
import sys
from pathlib import Path

from app.workflow import MultiFileWorkflowRunner, WorkflowConfig, WorkflowEngine, load_workflow_config


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Homework 2: 4-Agent Code Review, Safe Fix & Verification Workflow")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--file", type=Path, help="Python file to review, safely patch, and verify")
    mode.add_argument("--dir", type=Path, help="Multi-file Python project directory (isolated temp copy + parallel gates)")
    mode.add_argument("--code", help="Python source code as inline text")
    mode.add_argument("--resume", metavar="WORKFLOW_ID", help="Resume a paused manual-approval workflow run")
    mode.add_argument("--history", action="store_true", help="List persisted workflow runs from --store")
    mode.add_argument("--events", metavar="WORKFLOW_ID", help="Replay persisted agent message events for a run")
    parser.add_argument("--tests", type=Path, help="Optional unittest Python file executed by VerifyAgent in isolation")
    parser.add_argument("--lessons", type=Path, default=Path(".homework2/lessons.json"), help="Path to lessons memory JSON")
    parser.add_argument("--respect-lessons", action="store_true", help="Skip auto-fix rules previously linked to rollbacks")
    parser.add_argument("--config", help="Preset name (default|strict_manual|review_only|declarative_audit) or path to YAML/JSON config")
    parser.add_argument("--approval", choices=("auto", "manual"), help="Override approval policy")
    parser.add_argument("--workflow-id", default=None)
    parser.add_argument("--max-rounds", type=int, default=None, help="Override maximum fix-and-reverify rounds (1-5)")
    parser.add_argument("--store", type=Path, default=Path(".homework2/runs.json"), help="Path to run store (JSON, or SQLite when ending with .db/.sqlite/.sqlite3)")
    parser.add_argument("--approve", action="store_true", help="Approve pending patch when using --resume")
    parser.add_argument("--reject", action="store_true", help="Reject pending patch when using --resume")
    parser.add_argument("--feedback", default="", help="Optional human reviewer feedback for --resume")
    parser.add_argument("--format", choices=("text", "markdown", "json"), default="text")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Shortcut for --format json")
    parser.add_argument("--output", type=Path, help="Optional file path to save the rendered report")
    return parser


def render_text(result) -> str:
    state = result.state
    lines = [
        f"Workflow: {state.workflow_id} ({state.status} | verification_passed={state.verification_passed})"
    ]
    for i, review in enumerate(state.review_runs, start=1):
        lines.append(f"\nReview {i}: {len(review.issues)} issue(s)")
        for issue in review.issues:
            where = f"line {issue.line}" if issue.line else "file"
            lines.append(f"- [{issue.severity}] {issue.rule_id} {where}: {issue.message}")
            lines.append(f"  建议：{issue.suggestion}")
    if state.status == "awaiting_approval" and state.pending_patch:
        lines.append("\n[AWAITING HUMAN APPROVAL] Proposed Patch:")
        lines.append(state.pending_patch["diff"].rstrip())
        lines.append(f"Run with --resume {state.workflow_id} --approve (or --reject) to continue.")
    elif state.patches:
        lines.append("\nPatch:")
        diff = "".join(
            difflib.unified_diff(
                state.original_code.splitlines(keepends=True),
                state.current_code.splitlines(keepends=True),
                fromfile="before.py",
                tofile="after.py",
            )
        )
        lines.append(diff.rstrip())
    else:
        lines.append("\nNo automatic patch was applicable.")

    executed = [t for t in state.test_runs if t.get("executed")]
    if executed:
        lines.append("\nSubprocess Verification Runs:")
        for idx, t in enumerate(executed, 1):
            lines.append(f"- #{idx} [{t['phase']}] {'PASS' if t['ok'] else 'FAIL'} (exit={t['exit_code']}, {t['duration_ms']}ms)")

    lines.append(f"\nMessages exchanged: {len(state.messages)}")
    for message in state.messages:
        lines.append(f"{message.sequence}. {message.sender} -> {message.recipient}: {message.kind}")
    return "\n".join(lines)


def _read_file_checked(path: Path) -> str | None:
    if not path.exists():
        print(f"Error: file not found: {path}", file=sys.stderr)
        return None
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        print(f"Error: failed to read {path}: {exc}", file=sys.stderr)
        return None


def main() -> int:
    args = build_parser().parse_args()
    cfg = load_workflow_config(args.config)
    if args.approval:
        cfg = WorkflowConfig(
            name=cfg.name,
            approval_policy=args.approval,
            max_rounds=cfg.max_rounds,
            auto_fix_rules=cfg.auto_fix_rules,
            run_tests=cfg.run_tests,
            test_timeout_sec=cfg.test_timeout_sec,
            rollback_on_test_failure=cfg.rollback_on_test_failure,
            rollback_on_static_regression=cfg.rollback_on_static_regression,
            stages=cfg.stages,
        )

    if args.history:
        engine = WorkflowEngine(store_path=args.store, config=cfg)
        summaries = engine.store.list_summaries()
        if args.as_json or args.format == "json":
            print(json.dumps(summaries, ensure_ascii=False, indent=2))
        else:
            if not summaries:
                print("暂无历史运行记录。")
            for item in summaries:
                print(
                    f"- {item['workflow_id']} | status={item['status']} | cfg={item['config_name']} "
                    f"| patches={item['patch_count']} | remaining={item['remaining_issues']} | ok={item['verification_passed']}"
                )
        return 0

    if args.events:
        engine = WorkflowEngine(store_path=args.store, config=cfg)
        events = engine.store.list_events(args.events)
        if not events:
            print(f"Error: no events found for workflow_id={args.events}", file=sys.stderr)
            return 2
        if args.as_json or args.format == "json":
            print(json.dumps(events, ensure_ascii=False, indent=2))
        else:
            for ev in events:
                print(f"{ev['sequence']}. {ev['sender']} -> {ev['recipient']} [{ev['kind']}] {json.dumps(ev['payload'], ensure_ascii=False)}")
        return 0

    if args.dir is not None:
        if not args.dir.is_dir():
            print(f"Error: directory not found: {args.dir}", file=sys.stderr)
            return 2
        runner = MultiFileWorkflowRunner(
            config=cfg,
            lessons_path=args.lessons,
            respect_lessons=args.respect_lessons,
        )
        summary = runner.run_on_directory(args.dir, workflow_id=args.workflow_id)
        fmt = "json" if args.as_json else args.format
        if fmt == "json":
            rendered = json.dumps(summary, ensure_ascii=False, indent=2)
        else:
            rendered = summary["report_markdown"]
        if args.output is not None:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(rendered, encoding="utf-8")
        print(rendered)
        return 0

    engine = WorkflowEngine(store_path=args.store, max_rounds=args.max_rounds, config=cfg)

    if args.resume:
        approved = not args.reject
        try:
            result = engine.resume_sync(args.resume, approved=approved, feedback=args.feedback)
        except (KeyError, ValueError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2
    else:
        if args.file is not None:
            code = _read_file_checked(args.file)
            if code is None:
                return 2
        else:
            code = args.code or ""

        test_code = None
        if args.tests is not None:
            test_code = _read_file_checked(args.tests)
            if test_code is None:
                return 2

        result = engine.run_sync(code, workflow_id=args.workflow_id or "homework2-demo", test_code=test_code)

    fmt = "json" if args.as_json else args.format
    if fmt == "json":
        rendered = json.dumps(result.to_dict(), ensure_ascii=False, indent=2)
    elif fmt == "markdown":
        rendered = result.state.report_markdown or render_text(result)
    else:
        rendered = render_text(result)

    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
    print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
