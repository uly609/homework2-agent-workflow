"""在不修改引擎的前提下，给审查阶段加入第二个 Agent。

运行：PYTHONPATH=backend python3 examples/custom_agent.py
"""

from __future__ import annotations

import ast
import tempfile
from pathlib import Path

from app.code_agent.schemas import CodeIssue
from app.workflow.agents import ReviewAgent
from app.workflow.engine import WorkflowEngine
from app.workflow.models import WorkflowState


class TeamRuleAgent:
    """检查团队约定：提交的代码里不保留调试用 print。"""

    def run(self, state: WorkflowState) -> None:
        review = state.review_runs[-1]
        if any(issue.rule_id == "PY001" for issue in review.issues):
            return
        found = [
            CodeIssue(
                rule_id="TEAM001",
                severity="info",
                line=node.lineno,
                message="残留调试用 print。",
                suggestion="改用 logging，或在提交前删除。",
            )
            for node in ast.walk(ast.parse(state.current_code))
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "print"
        ]
        review.issues.extend(found)
        state.send(
            "team_rule_agent",
            "fix_agent",
            "team_rules_checked",
            {"issue_count": len(found), "lines": [issue.line for issue in found]},
        )


class ReviewWithTeamRules(ReviewAgent):
    """先执行内置审查，再把同一份共享状态交给 TeamRuleAgent。"""

    def __init__(self, memory_path: Path | None = None) -> None:
        super().__init__(memory_path)
        self.team_rules = TeamRuleAgent()

    async def run(self, state: WorkflowState) -> None:
        await super().run(state)
        self.team_rules.run(state)


SAMPLE = '''def parse(value):
    try:
        print("debug", value)
        return int(value)
    except:
        return None
'''


def main() -> None:
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        engine = WorkflowEngine(
            store_path=root / "runs.json",
            reviewer=ReviewWithTeamRules(root / "memory.json"),
        )
        state = engine.run_sync(SAMPLE, workflow_id="custom-agent-demo").state
    for message in state.messages:
        print(f"{message.sequence}. {message.sender} -> {message.recipient}: {message.kind}")
    print("剩余问题：", [issue.rule_id for issue in state.review_runs[-1].issues])


if __name__ == "__main__":
    main()
