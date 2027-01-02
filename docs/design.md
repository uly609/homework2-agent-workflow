# HW2 设计文档

## 1. 目标与范围

输入 Python 源码和可选单元测试，由四个核心 Agent（及可扩展注册表门禁）完成审查、受限安全修复、实际验证和报告。默认离线运行，也可接入在线模型。自动修复只处理四类确定性安全问题（`PY002`/`PY006`/`PY011`/`PY012`），其余留给人工。

项目有两条执行路径：

| 路径 | 入口 | 特点 |
|---|---|---|
| 单文件 | `WorkflowEngine` | 完整状态、人工审批、暂停与恢复、多轮复审 |
| 多文件 | `MultiFileWorkflowRunner` | 在内存副本上修复，并行检查，整批回滚，生成 SHA-256 清单 |

多文件路径复用审查与修复 Agent，但没有人工审批。下文的消息和状态约定适用于单文件路径。

## 2. 单文件流程

```mermaid
flowchart TD
    A[源码 + 可选单测 + 配置] --> B{有单测且允许运行?}
    B -- 是 --> B1[VerifyAgent 运行基线测试] --> C
    B -- 否 --> C[ReviewAgent 审查]
    C --> D{有问题且未达轮次上限?}
    D -- 否 --> K[ReportAgent 生成报告]
    D -- 是 --> F{FixAgent 能生成安全补丁?}
    F -- 否 --> K
    F -- 是 --> G{需要人工审批?}
    G -- 是 --> H[保存状态并暂停]
    H -- 拒绝 --> K
    H -- 批准 --> I[应用补丁]
    G -- 否 --> I
    I --> J[VerifyAgent 运行测试]
    J -- 失败且启用回滚 --> R[恢复修复前源码] --> K
    J -- 通过或没有测试 --> C
    K --> L[保存结果]
```

| 流程控制 | 实现 |
|---|---|
| 顺序 | 审查、修复、验证、报告 |
| 条件分支 | 无问题、无安全补丁、审批拒绝、测试失败分别进入不同分支 |
| 循环 | 修复后复审，`max_rounds` 限制为 1–5 |
| 并行 | 多文件路径同时运行静态检查和单元测试 |
| 暂停与恢复 | 人工审批前写入运行记录，恢复后从待审补丁继续 |

## 3. Agent 分工

| Agent | 读取 | 写入 | 不负责 |
|---|---|---|---|
| `ReviewAgent` | `current_code` | `review_runs` | 不修改源码 |
| `FixAgent` | 最近一次审查、允许修复的规则 | 补丁提案；获准后写 `current_code` 和 `patches` | 不判断测试是否通过 |
| `VerifyAgent` | `current_code`、`test_code` | `test_runs` | 不修改源码 |
| `ReportAgent` | 完整状态 | `report_markdown`、`verification_passed` | 不改变流程走向 |

`WorkflowEngine` 决定下一步、执行回滚并保存状态。Agent 不直接互相调用。

`status=completed` 只表示流程结束。`verification_passed=true` 还要求语法有效、没有剩余问题，并且最近一次实际执行的测试通过。没有提供测试时，报告会显示执行次数为 0。

## 4. 共享状态

`WorkflowState` 是单文件路径中唯一的共享状态，可完整转换为 JSON。

| 字段 | 含义 |
|---|---|
| `workflow_id`、`config`、`status` | 运行标识、配置和总体状态 |
| `original_code`、`current_code`、`test_code` | 原始源码、当前源码和可选测试 |
| `node_statuses` | 四个 Agent 的状态 |
| `review_runs`、`test_runs`、`patches` | 每轮审查、测试回执和已应用补丁 |
| `pending_patch`、`approval_history` | 待审批补丁和审批记录 |
| `messages` | 按顺序记录的交接消息 |
| `rounds_executed` | 已进入的修复轮次 |
| `verification_passed`、`report_markdown`、`error` | 验收结论、报告和预留的错误信息 |

总体状态为 `created`、`running`、`awaiting_approval` 或 `completed`。节点状态包括 `pending`、`running`、`passed`、`failed`、`skipped`、`awaiting_approval` 和 `rolled_back`。

## 5. 消息协议

状态保存完整产物，消息说明谁在何时交出了什么。每条消息都是一个 `WorkflowMessage`：

```json
{
  "sequence": 2,
  "sender": "review_agent",
  "recipient": "workflow",
  "kind": "review_completed",
  "payload": {"run": 1, "issue_count": 4, "rules": ["PY004", "PY011", "PY003", "PY002"]},
  "created_at": "2027-01-02T06:28:32+00:00"
}
```

`sequence` 在一次运行内从 1 递增，恢复后继续编号。

| 消息 | 发送方 → 接收方 | 主要内容 |
|---|---|---|
| `review_requested` / `review_completed` | 引擎 ↔ 审查 | 轮次 / 问题数与规则 |
| `fix_requested` / `fix_completed` | 引擎 ↔ 修复 | 审查轮次 / 修改行与未解决规则 |
| `fix_skipped` | 引擎 → 引擎 | 首轮没有问题 |
| `verify_requested` / `verify_completed` / `verify_skipped` | 引擎 ↔ 验证 | 阶段 / 结果与耗时 / 跳过原因 |
| `approval_requested` / `approval_decided` | 引擎 ↔ 人工 | Diff / 决定与意见 |
| `patch_rolled_back` | 修复 → 引擎 | 补丁未通过语法检查，未被应用 |
| `patch_rolled_back_test_failure` | 引擎 → 修复 | 测试退出码，源码已恢复 |
| `report_requested` / `report_generated` | 引擎 ↔ 报告 | 审查次数 / 验收摘要 |
| `workflow_completed` | 引擎 → 调用方 | 补丁数、剩余问题数和验收结论 |

## 6. 多文件流程

```mermaid
flowchart LR
    A[读取项目] --> B[逐文件审查并生成补丁]
    B --> C[静态检查]
    B --> D[临时目录运行 unittest]
    C --> E{汇合}
    D --> E
    E -- 单测失败 --> F[整批回滚并记录规则]
    E -- 单测通过 --> G[报告与 SHA-256 清单]
    F --> G
```

原项目目录不会被改写。单测失败时撤销全部补丁，并把相关规则写入 `.homework2/lessons.json`。使用 `--respect-lessons` 时，后续运行会跳过这些规则。

静态检查仍有剩余问题时不会回滚，因为这些问题可能原本就存在，但最终验收会标为未通过。清单用于检查交付文件是否变化，不是数字签名。

## 7. 审查规则与修复权限

与 HW1 统一使用 `PY001`–`PY014` 共 14 条规则编号：

| 规则 | 含义 | 自动修复 |
|---|---|---|
| PY001 | 语法错误 | 否 |
| PY002 | 裸 except | 改为 `except Exception:` |
| PY003 | 可变默认参数 | 否 |
| PY004 | eval | 否 |
| PY005 | 字面量除数为零 | 否 |
| PY006 | `assert (cond, msg)` 非空元组断言 | 去掉单行元组外层括号恢复断言生效 |
| PY007 | 使用 `is`/`is not` 比较字面量 | 否 |
| PY008 | 函数圈复杂度 >= 8 或超过 45 行 | 否 |
| PY009 | `exec`、`subprocess(..., shell=True)`、不可信 `pickle`、`os.system` | 否 |
| PY010 | 疑似硬编码敏感凭据 | 否 |
| PY011 | 未使用的顶层 import | 仅删除单独一行的 `import x` |
| PY012 | 使用 `==`/`!=` 比较 `None` | 改为 `is None` / `is not None` |
| PY013 | 裸 `open()` 未使用 `with` 上下文 | 否 |
| PY014 | 显式异常类型后的空 `except ...: pass` | 否 |

PY001–PY014 与 HW1 保持编号和语义一致，自动修复仅在白名单内启用四类确定性规则（`PY002`/`PY006`/`PY011`/`PY012`）。

## 8. 错误处理与安全边界

| 情况 | 处理方式 |
|---|---|
| 补丁产生语法错误 | 不应用补丁，源码保持不变 |
| 单测失败或超时 | 启用回滚时恢复修复前源码 |
| 审批后测试失败 | 回滚并结束，不重复提交相同补丁 |
| 在线模型不可用 | 使用静态审查结果，并记录降级原因 |
| 运行编号不存在或不在等待审批 | 拒绝恢复 |
| 配置值超出范围 | 启动前报错 |

审查和修复只解析源码。验证阶段会真正执行源码与测试，临时目录和超时不构成安全沙箱，只能用于可信代码。

## 9. 如何扩展

### 增加一个 Agent

[`examples/custom_agent.py`](../examples/custom_agent.py) 在审查阶段加入了 `TeamRuleAgent`，用来检查调试用 `print`，没有修改引擎：

1. 新 Agent 实现 `run(state)`，读取共享状态，写入自己的结果。
2. 用 `state.send()` 发布消息，让日志和报告能看到这次交接。
3. 继承现有阶段，先执行内置 Agent，再执行新 Agent。
4. 通过 `WorkflowEngine(reviewer=...)` 注入。

```python
class ReviewWithTeamRules(ReviewAgent):
    def __init__(self, memory_path=None):
        super().__init__(memory_path)
        self.team_rules = TeamRuleAgent()

    async def run(self, state):
        await super().run(state)
        self.team_rules.run(state)
```

```bash
PYTHONPATH=backend python3 examples/custom_agent.py
```

该示例由 `test_extra_agent_joins_review_without_engine_changes` 覆盖。

### 声明式阶段编排与 `AgentRegistry`

除了替换核心角色，还可以通过 [`registry.py`](../backend/app/workflow/registry.py) 注册任意同步或异步阶段，并在 YAML 的 `stages` 字段中声明式编排执行顺序，**无需修改 `WorkflowEngine`**：

- 内置可扩展阶段：`security_gate`（标记 `PY004`/`PY009` 高危执行规则）与 `complexity_gate`（汇总 `PY008` 高复杂度函数）。
- 自定义阶段若将 `state.node_statuses[stage]` 设为 `"blocked"`，引擎会跳过自动修复并直接进入报告阶段。
- 参见 [`workflows/declarative_audit.yaml`](../workflows/declarative_audit.yaml) 与 `backend/tests/test_declarative_and_sqlite.py`。

### 持久化与事件回放

`WorkflowRunStore` 默认写入 JSON；当 `--store` 路径以 `.db` / `.sqlite` / `.sqlite3` 结尾时自动切换为 `SQLiteRunStore`，在 `workflow_runs` 与 `workflow_events` 两张表中持久保存完整状态与结构化消息时间线，支持 `--history` 列出历史运行与 `--events <id>` 按序回放。

### 静态回归回滚门禁

配置 `rollback_on_static_regression: true` 后，除单测失败回滚外，若补丁复审后静态问题总数上升或新增 `error` 级规则，同样自动回滚并记录 `patch_rolled_back_static_regression` 事件。

### 其他扩展

- **替换角色**：传入 `reviewer`、`fixer`、`verifier` 或 `reporter`，保持对应方法的参数和返回值。
- **调整策略**：复制 `workflows/default.yaml` 或 `workflows/declarative_audit.yaml`，修改审批方式、轮次、允许修复的规则（`PY002`/`PY006`/`PY011`/`PY012`）、`stages` 与回滚开关。
- **增加规则**：在 `analyze_python` 中添加问题（当前已与 HW1 统一为 `PY001`–`PY014`）。若要自动修复，还需在 `FixAgent` 中实现补丁并补充测试。

恢复暂停的运行时，要重新传入自定义对象和注册表。

## 10. 测试与基准评测

```bash
PYTHONPATH=backend python3 -m pytest backend/tests -q
PYTHONPATH=backend python3 scripts/run_benchmark.py --markdown-out docs/benchmark.md
```

共 63 个用例，分布在 12 个文件中，覆盖主流程、声明式阶段与 `AgentRegistry`、并行门禁与条件分支、第二业务领域复用、14 条统一规则矩阵、审批恢复、超时、测试/静态回归双回滚、SQLite 持久化与 Web/CLI 事件回放、多文件并行检查、经验记录、交付清单、配置、CLI 模型和自定义 Agent；另附 10 个端到端离线评测场景（见 [`docs/benchmark.md`](benchmark.md)）与双领域扩展说明（见 [`docs/architecture-and-extensibility.md`](architecture-and-extensibility.md)）。
