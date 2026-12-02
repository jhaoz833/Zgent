from __future__ import annotations

import asyncio

import pytest

from zgent.tasks.gateway import ToolGateway, ToolPolicy
from zgent.tools.base import ToolRegistry


def _registry(flaky: dict[str, int]) -> ToolRegistry:
    registry = ToolRegistry()

    @registry.tool("总是成功的工具")
    def ok(value: int = 1) -> str:
        return f"value={value}"

    @registry.tool("前几次失败的工具")
    def flaky_tool() -> str:
        remaining = flaky.get("count", 0)
        if remaining > 0:
            flaky["count"] = remaining - 1
            raise RuntimeError("boom")
        return "done"

    @registry.tool("返回超长输出的工具")
    def long_tool() -> str:
        return "x" * 500

    return registry


def _invoke(gateway: ToolGateway, name: str, args=None, allowed=None):
    return asyncio.run(gateway.invoke(name, args or {}, allowed=allowed))


def test_invoke_success_coerces_arguments():
    gateway = ToolGateway(_registry({}))
    outcome = _invoke(gateway, "ok", {"value": "3"})
    assert outcome.ok is True
    assert outcome.output == "value=3"
    assert outcome.attempts == 1


def test_invoke_blocks_tool_outside_allowlist():
    gateway = ToolGateway(_registry({}))
    outcome = _invoke(gateway, "ok", {}, allowed=["other"])
    assert outcome.ok is False
    assert "允许列表" in outcome.error


def test_invoke_reports_missing_tool_and_bad_arguments():
    gateway = ToolGateway(_registry({}))
    assert "不存在" in _invoke(gateway, "nope").error
    assert "类型错误" in _invoke(gateway, "ok", {"value": "abc"}).error


def test_invoke_retries_then_succeeds():
    flaky = {"count": 1}
    gateway = ToolGateway(
        _registry(flaky),
        policies={"flaky_tool": ToolPolicy(max_attempts=2, timeout=5.0)},
    )
    outcome = _invoke(gateway, "flaky_tool")
    assert outcome.ok is True
    assert outcome.attempts == 2


def test_invoke_truncates_long_output():
    gateway = ToolGateway(_registry({}), policies={"long_tool": ToolPolicy(output_limit=20)})
    outcome = _invoke(gateway, "long_tool")
    assert outcome.ok is True
    assert outcome.output.endswith("...[输出已截断]")
    assert len(outcome.output) <= 40


def test_invoke_does_not_retry_when_policy_forbids():
    flaky = {"count": 1}
    gateway = ToolGateway(
        _registry(flaky),
        policies={"flaky_tool": ToolPolicy(max_attempts=3, retryable=False)},
    )
    outcome = _invoke(gateway, "flaky_tool")
    assert outcome.ok is False
    assert outcome.attempts == 1
    assert "boom" in outcome.error


def test_timeout_is_reported():
    registry = ToolRegistry()

    @registry.tool("慢工具")
    async def slow() -> str:
        await asyncio.sleep(0.5)
        return "late"

    gateway = ToolGateway(registry, policies={"slow": ToolPolicy(timeout=0.05, max_attempts=1)})
    outcome = _invoke(gateway, "slow")
    assert outcome.ok is False
    assert "超时" in outcome.error


@pytest.mark.parametrize("allowed", [None, ["ok"]])
def test_allowlist_none_means_no_restriction(allowed):
    gateway = ToolGateway(_registry({}))
    assert _invoke(gateway, "ok", {}, allowed=allowed).ok is True
