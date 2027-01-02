# 开发记录与实测复盘

这篇笔记记录我把 HW2 从最初的双 Agent 演示脚本改成现在的 4-Agent 工作流时，实际碰到的问题和取舍。

## 1. 为什么限制 FixAgent 只自动修 `PY002` 和 `PY011`

写修复 Agent 时最容易冲动的地方是“想把所有规则都自动改掉”。但实际试了一下就发现不行：
- `PY003`（可变默认参数 `def f(items=[])`）改成 `items=None` 后，函数体里如果不小心漏改分支，或者调用方传了 `None` 预期报错，行为会悄悄变掉；
- `PY004` / `PY009`（`eval` / `exec` / `subprocess(..., shell=True)`）改法取决于真实业务语义，静态规则猜不出替代方案。

所以最后还是克制住了，只让 `FixAgent` 动两条机械且可逆的规则：独立裸 `except:` 收敛为 `except Exception:`，以及单独一行的未用顶层 `import` 移除；其余问题放进 `unresolved_rules`，老老实实交给人工处理。

## 2. 为什么专门加了子进程验真和自动回滚

后来写测试时故意构造了一个反例：源码里有一行 `import os` 没在函数体里直接用到，但外部单元测试检查了 `hasattr(target, "os")`（现实项目里确实经常有 re-export 模块给下游用的情况）。

如果没有运行测试，`FixAgent` 把 `import os` 删掉后，第二轮静态审查反而会亮绿灯（问题数 1 → 0），其实已经把下游接口改坏了。加了 `VerifyAgent` 在临时目录里拉子进程真跑 `unittest` 后，补丁一跑红就立刻把 `current_code` 和 `patches` 回滚回修前状态，并记录一条 `patch_rolled_back_test_failure` 消息。这个场景我直接留在了 Web 工作台的「场景 3」里，点一下就能复现。

## 3. 人工审批门怎么落地

如果只是命令行里 `input("y/n")` 卡住进程，刷新或换终端状态就丢了。所以把整份 `WorkflowState`（包含 `pending_patch` 的 Unified Diff）落盘到 `.homework2/runs.json`：
- `manual` 模式下走到补丁生成就停在 `awaiting_approval`，源码此时一字节未改；
- 之后既可以在网页里看 Diff 点批准/拒绝，也可以新开一个终端用 `--resume <id> --approve` 接着往下走。

## 4. 补上的多文件并行门禁、经验记忆与验签清单

后来把单文件流程进一步扩到了多文件目录（`examples/mini_ledger/`）：
- **隔离临时副本**：整个目录拷进临时目录跑修复和测试，原目录一字节不动；
- **并行双门禁**：用 `ThreadPoolExecutor` 并行跑静态 AST 复核和 `unittest discover`。单测失败时整批原子回滚；静态门禁仍有剩余问题时不回滚，只把最终验收标为未通过；
- **失败经验防复发（`LessonStore`）**：触发过回滚的规则记进 `.homework2/lessons.json`，下次带 `--respect-lessons` 时自动跳过，不再重复踩同一个坑；
- **SHA-256 交付清单（`manifest.py`）**：对交付文件逐个算 SHA-256 并提供独立校验函数，能发现文件变化。

## 5. 目前还没做到的地方

- **子进程隔离不是容器级沙箱**：`VerifyAgent` 和多文件动态门禁用的都是临时目录 + 超时强杀，只适合跑受信任的本地代码。
- **跨文件语义修复仍然保守**：即便支持了多文件目录，自动补丁依然只动无歧义的局部规则，不会跨文件自动重构接口签名。
- **仓库里的 `demo-video.mp4` 是早期终端版录屏**：新版 Web 工作台（含多文件项目按钮、审批门、回滚和 SHA-256 清单）可直接运行 `scripts/workflow_web.py` 在浏览器里体验。
