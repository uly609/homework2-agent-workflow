# 设计文档：多 Agent 代码审查、安全修复与验收工作流

## 1. 项目目标

本项目实现一个小型、可离线复现的多 Agent 协同工作流，展示多个职责单一的 Agent 如何围绕共享状态（`WorkflowState`）和结构化消息日志（`WorkflowMessage`）按条件分支与有界循环协作完成“审查 → 安全修复 → 复审 → 报告验签”端到端任务。

## 2. 工作流程图

```mermaid
flowchart TD
    A[输入 Python 源码] --> B[ReviewAgent：首轮静态审查\nPY001-PY008 + 结构摘要]
    B --> C{是否发现问题？}
    C -- 否 --> D[fix_skipped\n直接跳过修复]
    C -- 是 --> E[FixAgent：受限补丁\n仅修 PY002 / PY007]
    E --> F{AST 语法护栏校验\n且有实际改动？}
    F -- 语法异常 --> G[patch_rolled_back\n自动回滚保护]
    F -- 无可自动修项 --> H[保留 unresolved_rules\n交人工处理]
    F -- 补丁生效 --> I[ReviewAgent：复审修复后源码\n最多 max_rounds 轮]
    I --> J{仍有问题且未达轮次上限？}
    J -- 是 --> E
    J -- 否 --> K[ReportAgent：终验 AST + Diff + Markdown 报告]
    D --> K
    G --> K
    H --> K
    K --> L[WorkflowResult]
```

## 3. Agent 职责与协作边界

| Agent | 输入 | 核心职责 | 输出 / 发布消息 |
| :--- | :--- | :--- | :--- |
| **`ReviewAgent`** | `state.current_code` | 复用 HW1 `CodeReviewAgent`，执行 `PY001`–`PY008` AST 静态检查与结构摘要 | 追加 `review_runs`，发送 `review_completed` |
| **`FixAgent`** | 最新 `review_runs[-1]` | 仅对安全确定规则（`PY002`、`PY007`）打补丁，提交前执行 `ast.parse()` 护栏 | 更新 `current_code`、追加 `patches`，发送 `fix_completed` / `patch_rolled_back` |
| **`ReportAgent`** | `original_code`、`current_code`、`review_runs`、`patches` | 终验 AST 合法性、计算问题收敛数与 Unified Diff，渲染 Markdown 审计报告 | 写入 `verification_passed` 与 `report_markdown`，发送 `report_generated` |
| **`WorkflowEngine`** | 用户输入源码与 `max_rounds` | 控制阶段流转、条件分支、有界循环上限与完成态汇总 | 返回 `WorkflowResult` |

## 4. 共享状态与安全设计

- **不执行用户代码**：全流程基于 `ast` 静态解析，不调用 `exec`/`eval` 执行输入源码。
- **最小权限自动修复**：高风险语义问题（可变默认参数 `PY003`、`eval`/`exec` 注入 `PY004`/`PY005`、硬编码凭据 `PY006`）不会盲目改写，而是显式标注在 `unresolved_rules` 中提醒开发者人工修复。
- **AST 语法安全回滚**：`FixAgent` 在落盘补丁前强制调用 `ast.parse(candidate)`，杜绝“修一个 warning 把代码改出语法错误”的退化。
- **完整可追溯性**：所有 Agent 交互均通过 `state.send()` 记录单调递增序号、发送方、接收方、消息类型与 UTC 时间戳。

## 5. 测试验证

```bash
PYTHONPATH=backend python3 -m pytest backend/tests/test_homework2_workflow.py -v
```
