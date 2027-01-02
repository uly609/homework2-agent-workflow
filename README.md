# HW2：Python 代码审查、安全修复与验证工作流

[![CI](https://github.com/uly609/homework2-agent-workflow/actions/workflows/ci.yml/badge.svg)](https://github.com/uly609/homework2-agent-workflow/actions/workflows/ci.yml)

把代码审查、受限补丁、单测验证和报告生成拆成四个独立角色顺序协作，提供命令行和本机网页两种入口。补丁只在明确安全的范围内修改，支持先暂停看 Diff 再人工决定是否放行；如果外部单元测试跑挂，会自动把代码回滚到修改前，并记录触发回滚的规则供下次参考。

![本机工作台：人工审批与 Diff 预览](docs/images/webui-approval-gate.png)

## 评分点对照

| 评分项 | 实现 | 查看位置 |
|---|---|---|
| 流程完整性 40% | 审查、修复（4 类确定性安全补丁）、测试、复审和报告完整运行，支持声明式阶段、并行门禁、条件分支、循环、审批恢复与测试/静态回归双回滚 | [快速运行](#快速运行)、[`engine.py`](backend/app/workflow/engine.py)、[`run_demo.sh`](run_demo.sh) |
| Agent 协作 30% | 四个核心角色 + 注册表扩展门禁（`security_gate`/`complexity_gate`/`ParallelStageGroup`/`ConditionalStage`）通过共享状态交换产物、有序消息交接，支持 SQLite 持久化与 Web/CLI 事件回放 | [状态与消息协议](docs/design.md#4-共享状态)、[`dag.py`](backend/app/workflow/dag.py)、[`store.py`](backend/app/workflow/store.py) |
| 可扩展性 20% | 角色可替换、YAML 声明式 `stages` 编排、`AgentRegistry` 注册任意同步/异步阶段，并附**不改引擎跑通第二业务领域（技术文档审核）**的完整示例 | [`registry.py`](backend/app/workflow/registry.py)、[`domains.py`](backend/app/workflow/domains.py)、[`doc_pipeline.py`](examples/doc_pipeline.py) |
| 文档 10% | 流程图、状态字段、消息协议、双领域扩展架构、SQLite Schema、自动化 Benchmark 评测与实测复盘 | [设计文档](docs/design.md)、[架构与扩展说明](docs/architecture-and-extensibility.md)、[基准评测](docs/benchmark.md) |

```mermaid
flowchart LR
    A[ReviewAgent<br/>审查] --> B[FixAgent<br/>生成补丁]
    B --> C{人工审批<br/>可选}
    C -->|批准或自动| D[VerifyAgent<br/>运行测试]
    C -->|拒绝| E[ReportAgent<br/>生成报告]
    D -->|通过后复审| A
    D -->|失败则回滚| E
    A -->|无问题或达到上限| E
```

## 快速运行

需要 Python 3.9+（推荐 3.10+）。

```bash
python3 -m pip install -r requirements.txt
PYTHONPATH=backend python3 scripts/workflow_web.py --open-browser
```

打开 http://127.0.0.1:8770 后，可以在左上角切换三个预置场景，或者点顶部绿色按钮运行内置的多文件账本示例（`examples/mini_ledger/`）：

1. 场景 1：把裸 `except:` 收敛成 `except Exception:`，并在隔离子进程里跑通 `unittest`。
2. 场景 2：开启 `manual` 审批门，生成补丁后先暂停展示 Diff，人工点批准或拒绝后再往下走；`eval` 和可变默认参数留给人工处理。
3. 场景 3：用一条故意依赖 `target.os` 的单测演示删除 `import os` 触发失败后的自动回滚。

## 命令行用法

```bash
# 1) 多文件项目隔离运行（拷贝到临时目录 → 多文件修复 → 并行静态/单测双门禁 → 生成 SHA-256 交付清单）
PYTHONPATH=backend python3 scripts/homework2_workflow.py \
  --dir examples/mini_ledger --respect-lessons

# 2) 单文件全自动修复并运行外部单元测试
PYTHONPATH=backend python3 scripts/homework2_workflow.py \
  --file examples/unsafe_example.py \
  --tests examples/test_unsafe_example.py \
  --config workflows/default.yaml

# 3) 人工审批门：先暂停生成待审补丁，再用 --resume 批准或拒绝
PYTHONPATH=backend python3 scripts/homework2_workflow.py \
  --file examples/multi_issue_example.py \
  --config workflows/strict_manual.yaml --workflow-id demo-manual

PYTHONPATH=backend python3 scripts/homework2_workflow.py \
  --resume demo-manual --approve --feedback "确认仅修改裸 except 和未用 import" --format markdown

# 4) 声明式多阶段配置 + SQLite 持久化运行历史与事件时间线回放
PYTHONPATH=backend python3 scripts/homework2_workflow.py \
  --file examples/unsafe_example.py \
  --config workflows/declarative_audit.yaml \
  --store .homework2/runs.db --workflow-id audit-01
PYTHONPATH=backend python3 scripts/homework2_workflow.py --history --store .homework2/runs.db
PYTHONPATH=backend python3 scripts/homework2_workflow.py --events audit-01 --store .homework2/runs.db

# 5) 离线端到端基准评测（10 个场景，输出真实指标）
PYTHONPATH=backend python3 scripts/run_benchmark.py --markdown-out docs/benchmark.md
```

也支持直接传入 `--code`，以及通过 `CODE_AGENT_PROVIDER=agy`（本机 Antigravity CLI）、`CODE_AGENT_PROVIDER=codex`（本机 Codex CLI）或 `CODE_AGENT_API_URL` / `CODE_AGENT_API_KEY` / `CODE_AGENT_MODEL` 接入在线模型；未配置时全程离线确定性运行。

## 自动化测试

```bash
PYTHONPATH=backend python3 -m pytest backend/tests -v
```

63 个测试分布在 12 个文件中，覆盖工作流主循环、声明式阶段编排与 `AgentRegistry`、并行门禁与条件分支（`ParallelStageGroup`/`ConditionalStage`）、第二业务领域复用（Markdown 规格审计）、14 条统一规则矩阵、多文件隔离副本与并行双门禁、经验记忆防复发、SHA-256 交付校验、YAML/JSON 配置解析、人工审批暂停与恢复、子进程单测超时与测试/静态回归双回滚、SQLite 持久化与 Web/CLI 事件回放。

## 相关文档

- [架构与状态设计](docs/design.md)
- [声明式编排、双领域复用与 API 说明](docs/architecture-and-extensibility.md)
- [基准评测报告](docs/benchmark.md)
- [开发记录与实测复盘](docs/eval-notes.md)
- [CLI + 网页工作台全功能实操演示录屏（38 秒）](demo-video.mp4)

## 自定义工作流节点

运行 `PYTHONPATH=backend python3 examples/custom_agent.py`，可以看到新增的 `team_rule_agent` 参与审查并留下消息，引擎代码不需要改动。

四个角色支持可插拔实现。通过构造参数 reviewer、fixer、verifier、reporter 替换对应对象，保留原有状态传递和审批顺序。例如，在标准报告末尾增加审批次数：

```python
from app.workflow.agents import ReportAgent
from app.workflow.engine import WorkflowEngine

class AuditReporter(ReportAgent):
    def run(self, state):
        super().run(state)
        state.report_markdown += f"审批次数：{len(state.approval_history)}\n"

engine = WorkflowEngine(reporter=AuditReporter())
print(engine.run_sync("value = 42").state.report_markdown)
```

恢复运行时需重新传入自定义对象。配置文件只保存数据与已注册阶段名，不加载任意 Python 类。通过 `AgentRegistry.register()` + YAML `stages` 列表即可在不修改 `WorkflowEngine` 的情况下插入或编排自定义阶段（参见 `workflows/declarative_audit.yaml`）。

## 人工批准后的回滚

审批通过后若补丁造成单测失败，启用回滚时立即恢复源码并生成报告，避免再次请求审批相同补丁。completed 表示流程结束，是否通过请看 verification_passed。运行测试会执行提供的代码，子进程不是安全沙箱，只使用受信任的源码和测试。
