from __future__ import annotations

import inspect
from collections.abc import Callable
from typing import Any

from app.workflow.models import WorkflowState


class SecurityGateAgent:
    """Built-in extensible stage: inspects review findings for high-risk execution rules (PY004/PY009)."""

    HIGH_RISK_RULES = frozenset({"PY004", "PY009"})

    def run(self, state: WorkflowState) -> None:
        state.node_statuses["security_gate"] = "running"
        latest = state.review_runs[-1] if state.review_runs else None
        hits = sorted({i.rule_id for i in (latest.issues if latest else []) if i.rule_id in self.HIGH_RISK_RULES})
        if hits:
            state.node_statuses["security_gate"] = "flagged"
            state.send(
                "security_gate",
                "workflow",
                "security_gate_flagged",
                {
                    "high_risk_rules": hits,
                    "note": "检测到高危动态执行/命令注入规则，自动修复器不会自动改写此类风险，需人工审计。",
                },
            )
        else:
            state.node_statuses["security_gate"] = "passed"
            state.send("security_gate", "workflow", "security_gate_passed", {"high_risk_rules": []})


class ComplexityGateAgent:
    """Built-in extensible stage: summarizes PY008 complexity findings onto shared state messages."""

    def run(self, state: WorkflowState) -> None:
        state.node_statuses["complexity_gate"] = "running"
        latest = state.review_runs[-1] if state.review_runs else None
        complex_items = [i for i in (latest.issues if latest else []) if i.rule_id == "PY008"]
        state.node_statuses["complexity_gate"] = "passed"
        state.send(
            "complexity_gate",
            "workflow",
            "complexity_gate_checked",
            {"high_complexity_count": len(complex_items), "lines": [i.line for i in complex_items]},
        )


StageCallable = Callable[[WorkflowState], Any]


class AgentRegistry:
    """Registry for declarative custom workflow stages executed by WorkflowEngine."""

    def __init__(self) -> None:
        self._stages: dict[str, Any] = {}

    def register(self, name: str, agent: Any) -> None:
        key = name.strip()
        if not key or key.startswith("_"):
            raise ValueError("stage name must be a non-empty public identifier")
        if not (hasattr(agent, "run") or callable(agent)):
            raise TypeError("registered stage must provide a .run(state) method or be callable")
        self._stages[key] = agent

    def has(self, name: str) -> bool:
        return name in self._stages

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._stages))

    async def run_stage(self, name: str, state: WorkflowState) -> None:
        stage = self._stages.get(name)
        if stage is None:
            raise KeyError(f"stage is not registered: {name}")
        runner = stage.run if hasattr(stage, "run") else stage
        result = runner(state)
        if inspect.isawaitable(result):
            await result


def build_default_registry() -> AgentRegistry:
    registry = AgentRegistry()
    registry.register("security_gate", SecurityGateAgent())
    registry.register("complexity_gate", ComplexityGateAgent())
    return registry
