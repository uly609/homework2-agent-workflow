# 设计文档：4-Agent 代码审查、安全修复与隔离子进程验证工作流

## 1. 项目目标

本项目实现一个可离线复现、支持声明式配置与人工审批门的多 Agent 协同工作流，验证多个职责隔离的 Agent 如何围绕共享状态（`WorkflowState`）、持久化运行存储（`WorkflowRunStore`）与真实子进程测试门禁完成端到端软件工程任务。

## 2. 工作流程图

```mermaid
flowchart TD
    A[输入源码 + 可选单测 + YAML/JSON 配置] --> B{配置启用基线单测?}
    B -- 是 --> B1[VerifyAgent: 基线子进程 unittest]
    B -- 否 --> C
    B1 --> C[ReviewAgent: AST 静态审查 PY001-PY008]
    C --> D{是否发现问题?}
    D -- 否 --> E[fix_skipped 短路]
    D -- 是 --> F[FixAgent: 生成最小 AST 护栏补丁]
    F --> G{approval_policy == manual?}
    G -- 是 --> H[暂停 awaiting_approval\n持久化至 runs.json]
    H -->|人工拒绝| K
    H -->|人工批准| I[应用补丁]
    G -- 否 --> I
    I --> J[VerifyAgent: 隔离子进程重跑 unittest]
    J -->|测试回归失败| J1[自动回滚源码至修前状态\npatch_rolled_back_test_failure]
    J -->|通过或跳过| C2[ReviewAgent: 复审修复后源码]
    C2 -->|仍有问题且未达 max_rounds| F
    C2 -->|收敛或达上限| K[ReportAgent: AST 终验 + Diff + Markdown 审计报告]
    E --> K
    J1 --> K
    K --> L[持久化至 WorkflowRunStore 并返回 WorkflowResult]
```

## 3. 4-Agent 职责边界

| Agent | 读取状态 | 核心职责 | 产出与消息 |
| :--- | :--- | :--- | :--- |
| **`ReviewAgent`** | `current_code` | 复用 HW1 `CodeReviewAgent`，执行 `PY001`–`PY008` 与结构摘要 | 追加 `review_runs`，发布 `review_completed` |
| **`FixAgent`** | `review_runs[-1]`、`config.auto_fix_rules` | 仅对安全确定规则提出补丁，提交前做 `ast.parse()` 语法护栏 | 生成 `pending_patch` 或写入 `patches`，发布 `fix_completed` / `patch_rolled_back` |
| **`VerifyAgent`** | `current_code`、`test_code` | 在独立临时目录子进程运行 `unittest`（带超时），提供真实执行回执 | 追加 `test_runs`，发布 `verify_completed` / `verify_skipped` |
| **`ReportAgent`** | 完整 `WorkflowState` | 终验 AST 合法性、计算问题收敛数与 Unified Diff，生成审计报告 | 写入 `verification_passed` 与 `report_markdown`，发布 `report_generated` |

## 4. 安全与防作弊机制

1. **静态审查不执行待审源码**：`ReviewAgent` 与 `FixAgent` 仅依赖 Python `ast` 静态解析。
2. **双层回滚保护**：补丁提交前先过 AST 语法护栏；提交后由 `VerifyAgent` 在独立临时目录子进程跑测试，测试失败即自动回滚 `current_code` 与 `patches`。
3. **人工审批门持久化**：`manual` 模式下先冻结 `pending_patch` 并落盘 `runs.json`，源码在人工明确点击批准前保持零改动。
4. **最小权限自动修复**：高风险语义问题（`PY003`/`PY004`/`PY005`/`PY006`）绝不盲目改写，保留在 `unresolved_rules` 供人工处理。

## 节点替换与恢复语义

工作流引擎支持通过构造参数注入四个角色。默认对象在未传入实现时构造。外部调用方负责在恢复时重新注入同一类实现，避免将可执行对象序列化到存储中。报告节点写入共享状态后由引擎持久化。

回归测试包含一次跨引擎实例的人工审批。原测试依赖 target.os，修复节点删除未用导入后测试失败，启用自动回滚时引擎应恢复原始代码、清空待审批项，保留两次测试结果并结束，不再重新提交失败补丁。审批记录仍有且仅有一次。
