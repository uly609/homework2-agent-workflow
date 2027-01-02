# HW2 声明式编排架构、扩展协议与双领域复用说明

本文档补充说明工作流引擎的声明式扩展机制、并行与条件编排原语、SQLite 事件存储 Schema 以及第二业务领域复用案例，与 [`docs/design.md`](design.md) 配套阅读。

## 1. 引擎与扩展原语总览

```mermaid
flowchart LR
    YAML["YAML/JSON 策略<br/>stages + auto_fix_rules"] --> Engine["WorkflowEngine"]
    Reg["AgentRegistry"] --> Engine
    Engine --> Core["核心角色<br/>Review / Fix / Verify / Report"]
    Engine --> Par["ParallelStageGroup<br/>asyncio.gather 并发门禁"]
    Engine --> Cond["ConditionalStage<br/>has_errors / has_issues / 自定义谓词"]
    Engine --> Store["WorkflowRunStore<br/>JSON 或 SQLite 双表"]
```

| 模块 | 路径 | 职责 |
|---|---|---|
| 核心编排器 | `backend/app/workflow/engine.py` | 驱动核心四角色、解析声明式 `stages`、管理审批挂起/恢复及测试/静态回归双回滚 |
| 阶段注册表 | `backend/app/workflow/registry.py` | 统一注册同步/异步自定义阶段；内置 `security_gate` 与 `complexity_gate` |
| 并行与条件原语 | `backend/app/workflow/dag.py` | `ParallelStageGroup` 并发执行多门禁并汇合阻断信号；`ConditionalStage` 按状态谓词条件路由 |
| 持久化与事件回放 | `backend/app/workflow/store.py` | JSON 与 `SQLiteRunStore`（`workflow_runs` + `workflow_events` 索引表）统一封装 |
| 双领域复用示例 | `backend/app/workflow/domains.py`、`examples/doc_pipeline.py` | 不改引擎一行代码，复用同一引擎实现 Markdown 技术规格审计与安全润色流水线 |

## 2. 零修改引擎复用：第二业务领域验证

为了证明本框架不是写死在 Python 代码修复上的脚本，`backend/app/workflow/domains.py` 实现了完整的第二业务领域——**技术文档/API 规格审核与润色工作流**：

- **`DocReviewAgent`**：检查 `DOC001`（缺一级标题）、`DOC002`（非本机 `http://` 外链）、`DOC003`（残留 `TODO`/`TBD`/`FIXME`）、`DOC004`（未标注语言的裸代码块）。
- **`DocFixAgent`**：仅自动修复安全可逆的 `DOC002`（升级 `https://`）和 `DOC004`（补充 `text` 语言标签），将 `DOC003` 留给人工。
- **`DocVerifyAgent`**：校验代码块围栏配对完整性。
- **`DocReportAgent`**：汇总问题收敛与验收结论。

通过 `build_doc_audit_engine()` 直接注入标准 `WorkflowEngine`，自动继承人工审批暂停/恢复、SQLite 持久化、消息序列与回滚机制。

## 3. SQLite 持久化 Schema（`SQLiteRunStore`）

当 `--store` 路径以 `.db` / `.sqlite` / `.sqlite3` 结尾时自动启用：

- **`workflow_runs`**：按 `workflow_id` 索引每次运行的状态、配置名、审批策略、补丁数、剩余问题数、验收标志与完整 `state_json`。
- **`workflow_events`**：按 `(workflow_id, sequence)` 建联合索引，记录每条 Agent 交接消息，支持 CLI `--events <id>` 与 Web `GET /api/runs/<id>/events` 毫秒级回放。

## 4. 本机 Web 工作台 API（`scripts/workflow_web.py`）

| 路由 | 方法 | 说明 |
|---|---|---|
| `/api/scenarios` | `GET` | 返回预置演示场景与所有 `PRESET_CONFIGS`（含 `declarative_audit`） |
| `/api/runs` | `GET` / `POST` | 查询历史运行摘要；发起新运行（支持 `preset` 与 `approval_policy`） |
| `/api/runs/<id>` | `GET` | 获取单次运行完整状态 |
| `/api/runs/<id>/events` | `GET` | 按序回放该次运行的 Agent 协作事件时间线 |
| `/api/runs/<id>/decision` | `POST` | 人工审批批准或拒绝并恢复执行 |
| `/api/lessons` | `GET` | 查询因历史回滚沉淀的经验规则列表与阻断规则 |
| `/api/lessons/clear` | `POST` | 清空历史经验规则存储 |
| `/api/workspace-demo` | `POST` | 运行多文件账本隔离副本 + 并行双门禁 + SHA-256 清单 |
