from __future__ import annotations

import argparse
import asyncio
import json
import tempfile
import time
from pathlib import Path

from app.workflow import WorkflowEngine


async def evaluate(cases_path: Path) -> dict:
    cases = json.loads(cases_path.read_text(encoding="utf-8"))
    passed_cases = 0
    latencies_ms: list[float] = []
    details: list[dict] = []

    with tempfile.TemporaryDirectory(prefix="hw2-bench-") as tmp:
        tmp_path = Path(tmp)
        store_path = tmp_path / "runs.db"
        memory_path = tmp_path / "memory.json"

        for case in cases:
            t0 = time.perf_counter()
            engine = WorkflowEngine(
                memory_path=memory_path,
                store_path=store_path,
                config=case["config"],
            )
            res = await engine.run(
                case["code"],
                workflow_id=case["id"],
                test_code=case.get("test_code"),
            )
            if res.state.status == "awaiting_approval" and "resume_approve" in case:
                res = await engine.resume(
                    case["id"],
                    approved=bool(case["resume_approve"]),
                    feedback="benchmark",
                )
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            latencies_ms.append(elapsed_ms)

            state = res.state
            rolled_back = state.node_statuses.get("fix_agent") == "rolled_back"
            initial_issues = len(state.review_runs[0].issues) if state.review_runs else 0
            final_issues = len(state.review_runs[-1].issues) if state.review_runs else 0

            ok = (
                state.status == case["expect_status"]
                and state.verification_passed == case["expect_verification_passed"]
                and rolled_back == case["expect_rolled_back"]
                and len(state.patches) >= case["expect_min_patches"]
            )
            if ok:
                passed_cases += 1

            details.append(
                {
                    "id": case["id"],
                    "config": case["config"],
                    "status": state.status,
                    "issues_before": initial_issues,
                    "issues_after": final_issues,
                    "patches": len(state.patches),
                    "rolled_back": rolled_back,
                    "verification_passed": state.verification_passed,
                    "ok": ok,
                    "latency_ms": elapsed_ms,
                }
            )

    avg_ms = round(sum(latencies_ms) / len(latencies_ms), 2) if latencies_ms else 0.0
    return {
        "dataset": str(cases_path),
        "total_cases": len(cases),
        "passed_cases": passed_cases,
        "pass_rate": round(passed_cases / len(cases), 4) if cases else 1.0,
        "avg_latency_ms": avg_ms,
        "details": details,
    }


def render_markdown(report: dict) -> str:
    lines = [
        "# HW2 多 Agent 工作流离线基准评测结果",
        "",
        f"- 样本集：`{report['dataset']}`（共 `{report['total_cases']}` 例）",
        f"- 通过数：`{report['passed_cases']}/{report['total_cases']}`（通过率 `{report['pass_rate']}`）",
        f"- 平均单样本耗时：`{report['avg_latency_ms']} ms`（含独立子进程单测执行）",
        "",
        "| 样本 ID | 配置 | 问题收敛 | 补丁数 | 回滚 | 门禁通过 | 校验 | 耗时 (ms) |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in report["details"]:
        conv = f"{row['issues_before']} -> {row['issues_after']}"
        rb = "是" if row["rolled_back"] else "否"
        vp = "是" if row["verification_passed"] else "否"
        ok = "PASS" if row["ok"] else "FAIL"
        lines.append(
            f"| `{row['id']}` | `{row['config']}` | {conv} | {row['patches']} | {rb} | {vp} | {ok} | {row['latency_ms']} |"
        )
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Run HW2 workflow benchmark")
    parser.add_argument("--cases", type=Path, default=Path("benchmarks/hw2_cases.json"))
    parser.add_argument("--json", action="store_true", dest="as_json")
    parser.add_argument("--markdown-out", type=Path)
    args = parser.parse_args()

    report = asyncio.run(evaluate(args.cases))
    if args.markdown_out is not None:
        args.markdown_out.write_text(render_markdown(report), encoding="utf-8")
    if args.as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(render_markdown(report), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
