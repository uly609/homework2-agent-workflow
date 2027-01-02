"""Demonstrate running a completely different domain (Markdown Spec Audit) on the unmodified WorkflowEngine."""

from __future__ import annotations

from pathlib import Path

from app.workflow.domains import build_doc_audit_engine

SAMPLE_DOC = """# API 接入指南

查看文档：http://docs.example.org/guide
本地调试地址保持不变：http://127.0.0.1:8770

```
curl http://127.0.0.1:8770/api/scenarios
```
"""


def main() -> None:
    engine = build_doc_audit_engine(store_path=Path(".homework2/doc_runs.db"))
    result = engine.run_sync(SAMPLE_DOC, workflow_id="doc-domain-demo")
    print(result.state.report_markdown)
    print("=== 修复后文档 ===")
    print(result.state.current_code)


if __name__ == "__main__":
    main()
