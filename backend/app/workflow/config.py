from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class WorkflowConfig:
    name: str = "default"
    approval_policy: str = "auto"  # "auto" | "manual"
    max_rounds: int = 2
    auto_fix_rules: tuple[str, ...] = ("PY002", "PY011")
    run_tests: bool = True
    test_timeout_sec: float = 8.0
    rollback_on_test_failure: bool = True
    rollback_on_static_regression: bool = False
    stages: tuple[str, ...] = ("review", "fix", "verify", "report")

    def __post_init__(self) -> None:
        if self.approval_policy not in {"auto", "manual"}:
            raise ValueError(f"unsupported approval_policy: {self.approval_policy}")
        if self.max_rounds < 1 or self.max_rounds > 5:
            raise ValueError("max_rounds must be between 1 and 5")
        if not self.stages or "review" not in self.stages or "report" not in self.stages:
            raise ValueError("stages must include at least 'review' and 'report'")

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["auto_fix_rules"] = list(self.auto_fix_rules)
        data["stages"] = list(self.stages)
        return data


PRESET_CONFIGS: dict[str, WorkflowConfig] = {
    "default": WorkflowConfig(name="default", approval_policy="auto", max_rounds=2),
    "strict_manual": WorkflowConfig(
        name="strict_manual",
        approval_policy="manual",
        max_rounds=2,
        auto_fix_rules=("PY002", "PY011"),
        run_tests=True,
        rollback_on_test_failure=True,
    ),
    "review_only": WorkflowConfig(
        name="review_only",
        approval_policy="auto",
        max_rounds=1,
        auto_fix_rules=(),
        run_tests=True,
        stages=("review", "report"),
    ),
    "declarative_audit": WorkflowConfig(
        name="declarative_audit",
        approval_policy="auto",
        max_rounds=2,
        auto_fix_rules=("PY002", "PY006", "PY011", "PY012"),
        run_tests=True,
        rollback_on_test_failure=True,
        rollback_on_static_regression=True,
        stages=("review", "security_gate", "complexity_gate", "fix", "verify", "report"),
    ),
}


def _parse_simple_yaml(text: str) -> dict[str, Any]:
    """Parse a clean, flat/list subset of YAML without external dependencies."""
    data: dict[str, Any] = {}
    current_list_key: str | None = None
    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].rstrip()
        if not line.strip():
            continue
        stripped = line.strip()
        if stripped.startswith("- ") and current_list_key is not None:
            data[current_list_key].append(_coerce_scalar(stripped[2:].strip()))
            continue
        if ":" not in stripped:
            continue
        key, raw_val = stripped.split(":", 1)
        key = key.strip()
        val = raw_val.strip()
        if not val:
            data[key] = []
            current_list_key = key
        else:
            current_list_key = None
            if val.startswith("[") and val.endswith("]"):
                inner = val[1:-1].strip()
                data[key] = [_coerce_scalar(item.strip()) for item in inner.split(",") if item.strip()] if inner else []
            else:
                data[key] = _coerce_scalar(val)
    return data


def _coerce_scalar(value: str) -> Any:
    if (value.startswith('"') and value.endswith('"')) or (value.startswith("'") and value.endswith("'")):
        return value[1:-1]
    lower = value.lower()
    if lower == "true":
        return True
    if lower == "false":
        return False
    try:
        return int(value)
    except ValueError:
        pass
    try:
        return float(value)
    except ValueError:
        return value


def load_workflow_config(source: str | Path | WorkflowConfig | None) -> WorkflowConfig:
    if source is None:
        return PRESET_CONFIGS["default"]
    if isinstance(source, WorkflowConfig):
        return source
    if isinstance(source, str) and source in PRESET_CONFIGS:
        return PRESET_CONFIGS[source]
    path = Path(source)
    if not path.exists():
        raise FileNotFoundError(f"workflow config not found: {path}")
    text = path.read_text(encoding="utf-8")
    raw = json.loads(text) if path.suffix.lower() == ".json" else _parse_simple_yaml(text)
    if not isinstance(raw, dict):
        raise ValueError("workflow config must be a mapping")
    rules = raw.get("auto_fix_rules", ["PY002", "PY011"])
    stages = raw.get("stages", ["review", "fix", "verify", "report"])
    return WorkflowConfig(
        name=str(raw.get("name", path.stem)),
        approval_policy=str(raw.get("approval_policy", "auto")),
        max_rounds=int(raw.get("max_rounds", 2)),
        auto_fix_rules=tuple(str(r) for r in rules),
        run_tests=bool(raw.get("run_tests", True)),
        test_timeout_sec=float(raw.get("test_timeout_sec", 8.0)),
        rollback_on_test_failure=bool(raw.get("rollback_on_test_failure", True)),
        rollback_on_static_regression=bool(raw.get("rollback_on_static_regression", False)),
        stages=tuple(str(s) for s in stages),
    )
