from __future__ import annotations

from pathlib import Path
import pytest

from app.workflow.config import PRESET_CONFIGS, WorkflowConfig, load_workflow_config


def test_load_preset_and_yaml_configs() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    default_cfg = load_workflow_config(repo_root / "workflows" / "default.yaml")
    strict_cfg = load_workflow_config(repo_root / "workflows" / "strict_manual.yaml")

    assert default_cfg.name == "default"
    assert default_cfg.approval_policy == "auto"
    assert default_cfg.auto_fix_rules == ("PY002", "PY007")

    assert strict_cfg.name == "strict_manual"
    assert strict_cfg.approval_policy == "manual"
    assert strict_cfg.auto_fix_rules == ("PY002", "PY007")
    assert strict_cfg.rollback_on_test_failure is True


def test_load_json_config_and_validation(tmp_path) -> None:
    cfg_file = tmp_path / "custom.json"
    cfg_file.write_text('{"name":"custom","approval_policy":"manual","max_rounds":3,"auto_fix_rules":["PY002"]}', encoding="utf-8")
    cfg = load_workflow_config(cfg_file)
    assert cfg.name == "custom"
    assert cfg.max_rounds == 3
    assert cfg.auto_fix_rules == ("PY002",)

    assert load_workflow_config("review_only") == PRESET_CONFIGS["review_only"]

    with pytest.raises(ValueError):
        WorkflowConfig(approval_policy="invalid")
    with pytest.raises(ValueError):
        WorkflowConfig(max_rounds=10)
    with pytest.raises(FileNotFoundError):
        load_workflow_config(tmp_path / "missing.yaml")
