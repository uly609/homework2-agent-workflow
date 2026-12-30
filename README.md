# HW2：Python 代码审查、安全修复与验证工作流

[![CI](https://github.com/uly609/homework2-agent-workflow/actions/workflows/ci.yml/badge.svg)](https://github.com/uly609/homework2-agent-workflow/actions/workflows/ci.yml)

把代码审查、受限补丁、单测验证和报告生成拆成四个独立角色顺序协作，提供命令行和本机网页两种入口。补丁只在明确安全的范围内修改，支持先暂停看 Diff 再人工决定是否放行；如果外部单元测试跑挂，会自动把代码回滚到修改前，并记录触发回滚的规则供下次参考。

![本机工作台：人工审批与 Diff 预览](docs/images/webui-approval-gate.png)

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
```

也支持直接传入 `--code`，以及通过 `CODE_AGENT_PROVIDER=agy`（本机 Antigravity CLI）、`CODE_AGENT_PROVIDER=codex`（本机 Codex CLI）或 `CODE_AGENT_API_URL` / `CODE_AGENT_API_KEY` / `CODE_AGENT_MODEL` 接入在线模型；未配置时全程离线确定性运行。

## 自动化测试

```bash
PYTHONPATH=backend python3 -m pytest backend/tests -v
```

测试拆分为 9 个模块文件，覆盖工作流主循环、多文件隔离副本与并行双门禁、经验记忆防复发、SHA-256 交付验签、YAML/JSON 配置解析、人工审批暂停与恢复、子进程单测超时与自动回滚、Web HTTP 接口与 CLI。

## 相关文档

- [架构与状态设计](docs/design.md)
- [开发记录与实测复盘](docs/eval-notes.md)
- [早期终端演示录屏](demo-video.mp4)

## 自定义工作流节点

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

恢复运行时需重新传入自定义对象。配置文件只保存数据，不加载任意 Python 类。此机制可以更换节点实现，执行顺序仍由引擎控制。

## 人工批准后的回滚

审批通过后若补丁造成单测失败，启用回滚时立即恢复源码并生成报告，避免再次请求审批相同补丁。completed 表示流程结束，是否通过请看 verification_passed。运行测试会执行提供的代码，子进程不是安全沙箱，只使用受信任的源码和测试。
