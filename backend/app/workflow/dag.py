from __future__ import annotations

import asyncio
import inspect
from collections.abc import Callable
from typing import Any

from app.workflow.models import WorkflowState


class ParallelStageGroup:
    """Execute multiple independent agent stages concurrently via asyncio.gather and merge receipts."""

    def __init__(self, name: str, stages: dict[str, Any]) -> None:
        if not stages:
            raise ValueError("ParallelStageGroup requires at least one stage")
        self.name = name
        self.stages = dict(stages)

    async def _run_one(self, stage_name: str, agent: Any, state: WorkflowState) -> tuple[str, str]:
        runner = agent.run if hasattr(agent, "run") else agent
        result = runner(state)
        if inspect.isawaitable(result):
            await result
        return stage_name, state.node_statuses.get(stage_name, "passed")

    async def run(self, state: WorkflowState) -> None:
        state.node_statuses[self.name] = "running"
        try:
            outcomes = await asyncio.gather(
                *(self._run_one(stage_name, agent, state) for stage_name, agent in self.stages.items())
            )
        except Exception as exc:
            state.node_statuses[self.name] = "failed"
            state.send(self.name, "workflow", "parallel_group_failed", {"error": str(exc)})
            raise
        summary = dict(outcomes)
        blocked = [k for k, v in summary.items() if v == "blocked"]
        failed = [k for k, v in summary.items() if v == "failed"]
        if failed:
            state.node_statuses[self.name] = "failed"
        elif blocked:
            state.node_statuses[self.name] = "blocked"
        else:
            state.node_statuses[self.name] = "passed"
        state.send(
            self.name,
            "workflow",
            "parallel_group_completed",
            {"stages": summary, "blocked_by": blocked, "failed_by": failed},
        )


ConditionFn = Callable[[WorkflowState], bool]


class ConditionalStage:
    """Wrap any stage with a declarative state predicate (e.g. has_errors / has_issues / custom)."""

    PRESETS: dict[str, ConditionFn] = {
        "has_issues": lambda s: bool(s.review_runs and s.review_runs[-1].issues),
        "no_issues": lambda s: not (s.review_runs and s.review_runs[-1].issues),
        "has_errors": lambda s: bool(
            s.review_runs and any(i.severity == "error" for i in s.review_runs[-1].issues)
        ),
        "has_patches": lambda s: bool(s.patches),
    }

    def __init__(self, name: str, stage: Any, when: str | ConditionFn) -> None:
        self.name = name
        self.stage = stage
        if isinstance(when, str):
            if when not in self.PRESETS:
                raise ValueError(f"unsupported condition preset: {when}")
            self.predicate = self.PRESETS[when]
            self.when_label = when
        else:
            self.predicate = when
            self.when_label = getattr(when, "__name__", "custom")

    async def run(self, state: WorkflowState) -> None:
        if not self.predicate(state):
            state.node_statuses[self.name] = "skipped"
            state.send(
                self.name,
                "workflow",
                "conditional_stage_skipped",
                {"condition": self.when_label},
            )
            return
        runner = self.stage.run if hasattr(self.stage, "run") else self.stage
        result = runner(state)
        if inspect.isawaitable(result):
            await result
        if state.node_statuses.get(self.name) in (None, "pending", "running"):
            state.node_statuses[self.name] = "passed"
