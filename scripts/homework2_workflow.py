from __future__ import annotations

import argparse
import difflib
import json
import sys
from pathlib import Path

from app.workflow import WorkflowEngine


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Homework 2 multi-Agent code review & safe-fix workflow")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--file", type=Path, help="Python file to review and safely patch")
    source.add_argument("--code", help="Python source code as text")
    parser.add_argument("--workflow-id", default="homework2-demo")
    parser.add_argument("--max-rounds", type=int, default=2, help="Maximum fix-and-reverify rounds (default: 2)")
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
    if state.patches:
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
    lines.append(f"\nMessages exchanged: {len(state.messages)}")
    for message in state.messages:
        lines.append(f"{message.sequence}. {message.sender} -> {message.recipient}: {message.kind}")
    return "\n".join(lines)


def main() -> int:
    args = build_parser().parse_args()
    if args.file is not None:
        if not args.file.exists():
            print(f"Error: file not found: {args.file}", file=sys.stderr)
            return 2
        try:
            code = args.file.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            print(f"Error: failed to read {args.file}: {exc}", file=sys.stderr)
            return 2
    else:
        code = args.code or ""

    result = WorkflowEngine(max_rounds=args.max_rounds).run_sync(code, args.workflow_id)
    fmt = "json" if args.as_json else args.format
    if fmt == "json":
        rendered = json.dumps(result.to_dict(), ensure_ascii=False, indent=2)
    elif fmt == "markdown":
        rendered = result.state.report_markdown
    else:
        rendered = render_text(result)

    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
    print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
