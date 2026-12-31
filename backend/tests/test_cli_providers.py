from __future__ import annotations

import subprocess
from unittest.mock import Mock

import pytest

from app.code_agent.provider import (
    AntigravityCLIProvider,
    CodexCLIProvider,
    FakeCodeAgentProvider,
    build_provider,
)


def test_hw2_build_provider_supports_agy_codex_and_offline(monkeypatch) -> None:
    monkeypatch.setenv("CODE_AGENT_PROVIDER", "agy")
    assert isinstance(build_provider(), AntigravityCLIProvider)
    monkeypatch.setenv("CODE_AGENT_PROVIDER", "antigravity")
    assert isinstance(build_provider(), AntigravityCLIProvider)
    monkeypatch.setenv("CODE_AGENT_PROVIDER", "codex")
    assert isinstance(build_provider(), CodexCLIProvider)
    monkeypatch.setenv("CODE_AGENT_PROVIDER", "offline")
    assert isinstance(build_provider(), FakeCodeAgentProvider)


@pytest.mark.asyncio
async def test_hw2_antigravity_cli_provider_transport(monkeypatch) -> None:
    monkeypatch.setenv("CODE_AGENT_API_KEY", "secret-should-not-leak")
    monkeypatch.setattr(AntigravityCLIProvider, "_resolve_executable", staticmethod(lambda: "/usr/local/bin/agy"))
    execute = Mock(return_value=subprocess.CompletedProcess([], 0, "建议收敛裸 except"))
    monkeypatch.setattr("subprocess.run", execute)

    reply = await AntigravityCLIProvider().complete("review prompt")
    args = execute.call_args.args[0]
    opts = execute.call_args.kwargs
    assert "--sandbox" in args and any(a.startswith("--print=") and "review prompt" in a for a in args)
    assert "CODE_AGENT_API_KEY" not in opts["env"]
    assert reply.provider == "antigravity_cli" and reply.degraded is False
