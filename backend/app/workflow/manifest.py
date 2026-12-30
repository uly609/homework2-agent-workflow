from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from typing import Any


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def build_delivery_manifest(
    files: dict[str, str],
    *,
    workflow_id: str,
    verification_passed: bool,
) -> dict[str, Any]:
    """Build a deterministic SHA-256 verification manifest for delivered files."""
    entries: list[dict[str, Any]] = []
    bundle_hasher = hashlib.sha256()
    for rel_path in sorted(files):
        content = files[rel_path]
        digest = sha256_text(content)
        raw_bytes = content.encode("utf-8")
        entries.append(
            {
                "path": rel_path,
                "sha256": digest,
                "bytes": len(raw_bytes),
                "lines": len(content.splitlines()),
            }
        )
        bundle_hasher.update(f"{rel_path}:{digest}\n".encode("utf-8"))

    return {
        "workflow_id": workflow_id,
        "verification_passed": bool(verification_passed),
        "file_count": len(entries),
        "bundle_sha256": bundle_hasher.hexdigest(),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "files": entries,
    }


def verify_delivery_manifest(files: dict[str, str], manifest: dict[str, Any]) -> tuple[bool, list[str]]:
    """Recompute SHA-256 for each file and report any missing, extra, or tampered files."""
    errors: list[str] = []
    expected = {item["path"]: item["sha256"] for item in manifest.get("files", [])}
    for rel_path, expected_hash in expected.items():
        if rel_path not in files:
            errors.append(f"missing file: {rel_path}")
            continue
        actual_hash = sha256_text(files[rel_path])
        if actual_hash != expected_hash:
            errors.append(f"hash mismatch for {rel_path}")
    for rel_path in sorted(set(files) - set(expected)):
        errors.append(f"unexpected file: {rel_path}")
    return len(errors) == 0, errors
