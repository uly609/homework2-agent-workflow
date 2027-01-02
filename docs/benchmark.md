# HW2 多 Agent 工作流离线基准评测结果

- 样本集：`benchmarks/hw2_cases.json`（共 `10` 例）
- 通过数：`10/10`（通过率 `1.0`）
- 平均单样本耗时：`53.85 ms`（含独立子进程单测执行）

| 样本 ID | 配置 | 问题收敛 | 补丁数 | 回滚 | 门禁通过 | 校验 | 耗时 (ms) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `fix_py002_with_tests` | `default` | 1 -> 0 | 1 | 否 | 是 | PASS | 72.03 |
| `fix_py006_tuple_assert` | `declarative_audit` | 1 -> 0 | 1 | 否 | 是 | PASS | 69.19 |
| `fix_py011_unused_import` | `default` | 1 -> 0 | 1 | 否 | 是 | PASS | 69.6 |
| `fix_py012_eq_none` | `declarative_audit` | 1 -> 0 | 1 | 否 | 是 | PASS | 78.7 |
| `rollback_on_test_regression` | `default` | 1 -> 1 | 0 | 是 | 否 | PASS | 80.48 |
| `manual_approval_approve` | `strict_manual` | 1 -> 0 | 1 | 否 | 是 | PASS | 2.69 |
| `manual_approval_reject` | `strict_manual` | 1 -> 1 | 0 | 否 | 否 | PASS | 2.02 |
| `security_gate_flags_eval` | `declarative_audit` | 1 -> 1 | 0 | 否 | 否 | PASS | 1.17 |
| `clean_code_noop` | `declarative_audit` | 0 -> 0 | 0 | 否 | 是 | PASS | 41.14 |
| `multi_rule_combo_fix` | `declarative_audit` | 3 -> 0 | 3 | 否 | 是 | PASS | 121.44 |
