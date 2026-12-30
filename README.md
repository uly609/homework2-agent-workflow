# HW2：4-Agent 代码审查、安全修复、隔离子进程验真与审批工作流

[![CI](https://github.com/uly609/homework2-agent-workflow/actions/workflows/ci.yml/badge.svg)](https://github.com/uly609/homework2-agent-workflow/actions/workflows/ci.yml)

这是一个可离线复现、也可接入真实大模型的 **4-Agent 协同工作流平台（CLI + 本地 Web 工作台）**：基于声明式 YAML/JSON 配置编排 `ReviewAgent → FixAgent（含人工审批门）→ VerifyAgent（隔离子进程真跑单测 + 回归自动回滚）→ ReportAgent`，并持久化全部运行记录与消息日志。

## 核心亮点

- **4-Agent 显式分工与共享状态（`WorkflowState`）**：
  1. **`ReviewAgent`**：复用并升级 HW1 `CodeReviewAgent`（`PY001`–`PY008` AST 规则 + 代码结构摘要），输出结构化问题列表。
  2. **`FixAgent`**：仅对无语义歧义的安全规则（`PY002` 裸 `except:`、`PY007` 独立未用顶层 `import`）生成最小补丁，内置 **AST 语法护栏**；高危问题（`eval` / `exec` / 可变默认参数）明确保留在 `unresolved_rules` 交由人工处理。
  3. **`VerifyAgent`（真实子进程验真 + 自动回滚）**：在独立临时目录子进程中真实执行 `python -m unittest`（带超时控制）；若自动补丁导致已有测试失败，**自动回滚源码到修前状态**并记录 `patch_rolled_back_test_failure`。
  4. **`ReportAgent`**：汇总首/终轮问题收敛、测试执行回执、人工审批意见、Unified Diff 与 Agent 协作消息，输出 Markdown 审计报告。
- **人工审批门（Human-in-the-Loop）**：支持 `approval_policy: auto | manual`。`manual` 模式下生成补丁后暂停并持久化到 `.homework2/runs.json`，人工检查 Diff 后点击批准/拒绝或用 `--resume <id> --approve|--reject` 续跑。
- **声明式工作流配置**：内置 `workflows/default.yaml` 与 `workflows/strict_manual.yaml`（零外部依赖解析 YAML/JSON）。
- **零依赖本地 Web 工作台**：`scripts/workflow_web.py` 一键拉起浏览器界面，内置 3 个典型演示场景（自动清零、人工审批门、测试失败自动回滚）、4 节点状态条、历史运行回放与一键导出报告。

## 快速启动

需要 Python 3.9+（推荐 3.10+）。

```bash
python3 -m pip install -r requirements.txt

# 1) 启动本地 Web 工作台（推荐）
PYTHONPATH=backend python3 scripts/workflow_web.py --open-browser
# 浏览器访问 http://127.0.0.1:8770

# 2) CLI 全自动修复 + 真实单元测试验证
PYTHONPATH=backend python3 scripts/homework2_workflow.py \
  --file examples/unsafe_example.py \
  --tests examples/test_unsafe_example.py \
  --config workflows/default.yaml

# 3) CLI 人工审批门演示（暂停 → 审批续跑）
PYTHONPATH=backend python3 scripts/homework2_workflow.py \
  --file examples/multi_issue_example.py \
  --config workflows/strict_manual.yaml --workflow-id demo-manual
PYTHONPATH=backend python3 scripts/homework2_workflow.py \
  --resume demo-manual --approve --feedback "确认仅收敛裸 except 与移除未用 import" --format markdown
```

## 测试验证

```bash
PYTHONPATH=backend python3 -m pytest backend/tests -v
```

4 个模块化测试文件覆盖工作流引擎、YAML/JSON 配置、人工审批暂停/恢复、子进程验真与自动回滚、本地 Web HTTP API 及 CLI。

## 提交内容

- [`docs/design.md`](docs/design.md)：系统架构图、4-Agent 职责矩阵、审批暂停/恢复、测试回滚机制与共享状态模型。
- `workflows/`：`default.yaml`、`strict_manual.yaml` 声明式工作流配置。
- `scripts/`：`homework2_workflow.py`（CLI）与 `workflow_web.py` / `workflow.html` / `workflow.js`（本地 Web 工作台）。
- `examples/`：`unsafe_example.py`、`test_unsafe_example.py`、`multi_issue_example.py`、`clean_example.py`。
- `backend/tests/`：4 组自动化单元测试 + GitHub Actions CI（`.github/workflows/ci.yml`）。
- [`demo-video.mp4`](demo-video.mp4)：终端实机操作演示录屏。
