#!/usr/bin/env bash
set -euo pipefail

PY="${PYTHON:-python3}"
export PYTHONPATH=backend
export CODE_AGENT_PROVIDER="${CODE_AGENT_PROVIDER:-offline}"

echo "== 1) 声明式多阶段配置 + SQLite 持久化与事件回放 =="
"$PY" scripts/homework2_workflow.py \
  --file examples/unsafe_example.py \
  --tests examples/test_unsafe_example.py \
  --config workflows/declarative_audit.yaml \
  --store /tmp/hw2-demo.db \
  --workflow-id demo-audit-01
"$PY" scripts/homework2_workflow.py --events demo-audit-01 --store /tmp/hw2-demo.db

echo "== 2) 第二业务领域（Markdown 技术规格审核与润色）复用同一引擎 =="
"$PY" examples/doc_pipeline.py

echo "== 3) 运行离线 10 例端到端基准评测 =="
"$PY" scripts/run_benchmark.py
