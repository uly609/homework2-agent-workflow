# HW2：多 Agent 代码审查、安全修复与验收工作流

这是一个可离线复现、也可接入真实大模型的 **三 Agent 协同工作流（`ReviewAgent → FixAgent → ReviewAgent 复审 → ReportAgent`）**：复用并升级了 HW1 的 AST 代码审查 Agent，新增带 **AST 语法安全门禁** 的受限修复 Agent，以及自动生成 Diff 与验收审计报告的报告 Agent。

## 核心特性

- **三 Agent 显式职责分离**：
  1. `ReviewAgent`：调用 `CodeReviewAgent`（`PY001`–`PY008` + 结构摘要），发布 `review_completed` 消息；
  2. `FixAgent`：仅对确定安全、无语义歧义的问题自动打补丁（`PY002` 裸 `except:` → `except Exception:`、`PY007` 独立未用顶层 `import`），并内置 **AST 语法安全护栏**（若补丁破坏语法自动回滚并记录 `patch_rolled_back`）；高危语义问题（如 `eval` / `exec` / 可变默认参数）保留在 `unresolved_rules` 交由人工处理；
  3. `ReportAgent`：复核最终源码 AST 合法性、汇总首轮/终轮问题收敛与 Unified Diff，输出结构化 Markdown 审计报告。
- **有界条件返工循环**：支持 `--max-rounds` 配置返工上限；无问题直接走 `fix_skipped` 短路分支；仅在成功应用补丁后才触发复审。
- **共享状态与有序消息日志**：`WorkflowState` 完整记录原始源码、最终源码、每轮审查、补丁、报告及单调递增的 Agent 协作消息。

## 安装与运行

需要 Python 3.9+。

```bash
python3 -m pip install -r requirements.txt

# 1) 全自动清零示例（裸 except 自动修复并通过复审）
PYTHONPATH=backend python3 scripts/homework2_workflow.py --file examples/unsafe_example.py

# 2) 多问题混合示例（自动修复 PY002/PY007，保留 PY003/PY004 给人工，输出 Markdown 报告）
PYTHONPATH=backend python3 scripts/homework2_workflow.py \
  --file examples/multi_issue_example.py --format markdown

# 3) 干净代码短路分支（自动跳过修复与二轮复审）
PYTHONPATH=backend python3 scripts/homework2_workflow.py --file examples/clean_example.py --json
```

配置真实 OpenAI-compatible 模型服务（可选，不配置时离线确定性运行）：

```bash
export CODE_AGENT_API_URL=https://your-openai-compatible-endpoint/v1
export CODE_AGENT_API_KEY=your-key
export CODE_AGENT_MODEL=qwen-plus
```

## 测试验证

```bash
PYTHONPATH=backend python3 -m pytest backend/tests/test_homework2_workflow.py -v
```

## 提交内容

- [`docs/design.md`](docs/design.md)：架构图、三 Agent 职责、共享状态模型、AST 回滚安全机制与扩展方向。
- `examples/`：`unsafe_example.py`、`multi_issue_example.py`、`clean_example.py`（覆盖全修复、部分修复、跳过修复三条分支）。
- `backend/tests/test_homework2_workflow.py`：7 项端到端与边界单元测试。
- [`demo-video.mp4`](demo-video.mp4)：终端实机运行录屏。
