from __future__ import annotations

from app.workflow.lessons import LessonStore
from app.workflow.manifest import build_delivery_manifest, verify_delivery_manifest


def test_lesson_store_records_blocks_and_clears(tmp_path) -> None:
    store = LessonStore(tmp_path / "lessons.json")
    assert store.list_lessons() == []
    assert store.blocked_rules() == set()

    store.record("PY011", "removing unused import broke downstream attribute test", "test_rollback", "wf-1")
    store.record("PY002", "informational note", "info_only", "wf-2")
    assert len(store.list_lessons()) == 2
    assert store.blocked_rules() == {"PY011"}

    store.clear()
    assert store.list_lessons() == []


def test_delivery_manifest_builds_and_detects_tampering() -> None:
    files = {"ledger.py": "x = 1\n", "service.py": "y = 2\n"}
    manifest = build_delivery_manifest(files, workflow_id="wf-m1", verification_passed=True)
    assert manifest["file_count"] == 2
    assert len(manifest["bundle_sha256"]) == 64

    ok, errors = verify_delivery_manifest(files, manifest)
    assert ok is True
    assert errors == []

    # Tamper one file -> must be caught
    tampered = {"ledger.py": "x = 999\n", "service.py": "y = 2\n"}
    ok2, errors2 = verify_delivery_manifest(tampered, manifest)
    assert ok2 is False
    assert any("hash mismatch" in err for err in errors2)
