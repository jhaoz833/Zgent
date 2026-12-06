from __future__ import annotations

import asyncio

from zgent.contracts import RunSpec
from zgent.loop import Agent
from zgent.memory.session import Session
from zgent.providers.base import Chunk, ProviderError
from zgent.providers.openai_compat import _normalize_usage
from zgent.tools.base import ToolRegistry
from zgent.tools.gateway import ToolGateway
from zgent.types import Message


def _collect(agent, prompt, spec=None):
    async def run():
        return [event async for event in agent.run(prompt, spec)]

    return asyncio.run(run())


def _agent(tmp_path, provider, **kwargs):
    registry = ToolRegistry()
    return Agent(
        provider=provider,
        tools=registry,
        session=Session.new(tmp_path),
        system_prompt="BASE",
        gateway=ToolGateway(registry),
        **kwargs,
    )


class _UsageProvider:
    name = "stub"

    def __init__(self, usage=None):
        self.usage = usage
        self.calls = 0

    async def stream(self, messages, tools):
        self.calls += 1
        yield Chunk(text="这是答案。", usage=self.usage)


def test_normalize_usage_fills_missing_total():
    assert _normalize_usage({"prompt_tokens": 10, "completion_tokens": 5}) == {
        "prompt_tokens": 10,
        "completion_tokens": 5,
        "total_tokens": 15,
    }
    assert _normalize_usage(None) == {}
    assert _normalize_usage({"total_tokens": 7}) == {"total_tokens": 7}


def test_agent_reports_token_usage(tmp_path):
    provider = _UsageProvider(usage={"prompt_tokens": 120, "completion_tokens": 30, "total_tokens": 150})
    agent = _agent(tmp_path, provider)

    events = _collect(agent, "开始", RunSpec(goal="测试", max_steps=2, max_repairs=0))
    usage_events = [event for event in events if event.type == "usage"]
    assert usage_events
    assert usage_events[-1].data["total_tokens"] == 150
    assert usage_events[-1].data["estimated"] is False
    assert events[-1].type == "turn_end"
    assert events[-1].data["usage"]["prompt_tokens"] == 120
    assert events[-1].data["usage"]["completion_tokens"] == 30


def test_agent_estimates_usage_when_provider_reports_nothing(tmp_path):
    provider = _UsageProvider(usage=None)
    agent = _agent(tmp_path, provider)

    events = _collect(agent, "开始", RunSpec(goal="测试", max_steps=2, max_repairs=0))
    usage_events = [event for event in events if event.type == "usage"]
    assert usage_events
    assert usage_events[-1].data["estimated"] is True
    assert usage_events[-1].data["total_tokens"] > 0


class _ContextOverflowProvider:
    """第一次报上下文超限，第二次正常返回。"""

    name = "stub"

    def __init__(self):
        self.calls = 0

    async def stream(self, messages, tools):
        self.calls += 1
        if self.calls == 1:
            raise ProviderError("HTTP 400: maximum context length is 4096 tokens")
        yield Chunk(text="压缩后成功。", usage={"prompt_tokens": 10, "completion_tokens": 5})


def test_agent_compacts_and_retries_on_context_overflow(tmp_path):
    provider = _ContextOverflowProvider()
    agent = _agent(tmp_path, provider)

    events = _collect(agent, "开始", RunSpec(goal="测试", max_steps=3, max_repairs=0))
    compacted = [event for event in events if event.type == "context_compacted"]
    assert compacted, "上下文超限应该触发压缩事件"
    assert compacted[0].data["reason"] == "provider_context_error"
    assert provider.calls == 2
    assert any(event.type == "text_delta" and "压缩后成功" in event.data["text"] for event in events)
    assert not any(event.type == "error" for event in events)


class _AlwaysOverflowProvider:
    name = "stub"

    def __init__(self):
        self.calls = 0

    async def stream(self, messages, tools):
        self.calls += 1
        raise ProviderError("context length exceeded")
        yield  # pragma: no cover - 让它保持为异步生成器


def test_agent_gives_up_after_one_retry(tmp_path):
    provider = _AlwaysOverflowProvider()
    agent = _agent(tmp_path, provider)

    events = _collect(agent, "开始", RunSpec(goal="测试", max_steps=3, max_repairs=0))
    assert provider.calls == 2, "只压缩重试一次，不该无限重试"
    assert any(event.type == "error" for event in events)


def test_agent_emits_context_compacted_for_long_history(tmp_path):
    class _Provider:
        name = "stub"

        async def stream(self, messages, tools):
            yield Chunk(text="好的。")

    session = Session.new(tmp_path)
    for index in range(10):
        session.append(Message(role="user", content=f"第{index}个问题 " + "字" * 300))
        session.append(Message(role="assistant", content=f"第{index}个回答 " + "答" * 300))

    registry = ToolRegistry()
    agent = Agent(
        provider=_Provider(),
        tools=registry,
        session=session,
        system_prompt="BASE",
        gateway=ToolGateway(registry),
    )
    events = _collect(
        agent,
        "最后一个问题",
        RunSpec(goal="测试", max_steps=2, max_repairs=0, context_tokens=900),
    )
    compacted = [event for event in events if event.type == "context_compacted"]
    assert compacted
    assert compacted[0].data["dropped_messages"] > 0
    assert compacted[0].data["kept_tokens"] <= 900


def test_system_prompt_is_not_grown_by_repeated_summaries(tmp_path):
    """摘要只能进 system prompt 一次，多步之后不能被自己的摘要撑爆。"""

    class _Provider:
        name = "stub"

        def __init__(self):
            self.systems: list[str] = []

        async def stream(self, messages, tools):
            self.systems.append(messages[0].content)
            if len(self.systems) < 3:
                yield Chunk(text=f"第{len(self.systems)}步", tool_calls=[
                    ToolCall(id=f"c{len(self.systems)}", name="now", arguments="{}")
                ])
                return
            yield Chunk(text="收尾。")

    session = Session.new(tmp_path)
    for index in range(10):
        session.append(Message(role="user", content=f"第{index}个问题 " + "字" * 300))
        session.append(Message(role="assistant", content=f"第{index}个回答 " + "答" * 300))

    registry = ToolRegistry()
    provider = _Provider()
    agent = Agent(
        provider=provider,
        tools=registry,
        session=session,
        system_prompt="BASE",
        gateway=ToolGateway(registry),
    )
    _collect(
        agent,
        "最后一个问题",
        RunSpec(goal="测试", max_steps=4, max_repairs=0, context_tokens=900),
    )
    assert len(provider.systems) >= 2
    for system in provider.systems:
        assert system.count("# 早期上下文摘要") <= 1, "摘要不能被反复追加"
    # 摘要只应出现在真正发生压缩之后
    assert provider.systems[0].count("# 早期上下文摘要") == 0
