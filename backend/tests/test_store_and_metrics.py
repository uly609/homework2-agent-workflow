from __future__ import annotations

from app.workflow import WorkflowEngine, WorkflowRunStore
from app.workflow.metrics import summarize_run_metrics, summarize_store_metrics


def test_run_store_recovers_corrupt_json_and_enforces_limit(tmp_path) -> None:
    store_path = tmp_path / "runs.json"
    store_path.write_text("{corrupt-json", encoding="utf-8")
    store = WorkflowRunStore(store_path, limit=3)
    assert store.list_summaries() == []

    engine = WorkflowEngine(memory_path=tmp_path / "mem.json", store_path=store_path)
    for idx in range(5):
        engine.run_sync(f"x = {idx}\n", workflow_id=f"wf-{idx}")

    # Re-open with limit=3 and save one more
    bounded = WorkflowRunStore(store_path, limit=3)
    latest = engine.run_sync("x = 99\n", workflow_id="wf-99")
    bounded.save(latest.state)
    summaries = bounded.list_summaries()
    assert len(summaries) == 3
    assert summaries[0]["workflow_id"] == "wf-99"


def test_metrics_calculate_convergence_and_store_aggregates(tmp_path) -> None:
    store_path = tmp_path / "runs.json"
    engine = WorkflowEngine(memory_path=tmp_path / "mem.json", store_path=store_path)

    res1 = engine.run_sync("try:\n    a = 1\nexcept:\n    a = 0\n", workflow_id="m-1")
    m1 = summarize_run_metrics(res1.state)
    assert m1["initial_issues"] == 1
    assert m1["final_issues"] == 0
    assert m1["convergence_rate"] == 1.0
    assert m1["patches_applied"] == 1
    assert m1["rolled_back"] is False

    res2 = engine.run_sync("def f(x=[]):\n    return eval(x[0])\n", workflow_id="m-2")
    m2 = summarize_run_metrics(res2.state)
    assert m2["initial_issues"] == 2
    assert m2["final_issues"] == 2
    assert m2["convergence_rate"] == 0.0

    agg = summarize_store_metrics(WorkflowRunStore(store_path).list_summaries())
    assert agg["total_runs"] == 2
    assert agg["completed_runs"] == 2
    assert agg["verified_pass_runs"] == 1
    assert agg["total_patches"] == 1
