from __future__ import annotations

import asyncio
from pathlib import Path

from zgent.contracts import RunSpec, VerificationSpec
from zgent.loop import Agent
from zgent.memory.evidence import EvidenceStore
from zgent.memory.session import Session
from zgent.providers.base import Chunk
from zgent.skills import Skill
from zgent.tools.base import ToolRegistry
from zgent.tools.gateway import ToolGateway
from zgent.types import ToolCall


class _Provider:
    name = "stub"

    def __init__(self, responses):
        self.responses = iter(responses)
        self.systems = []

    async def stream(self, messages, tools):
        self.systems.append(messages[0].content)
        response = next(self.responses)
        if isinstance(response, ToolCall):
            yield Chunk(tool_calls=[response], finish_reason="tool_calls")
        else:
            yield Chunk(text=response)
        yield Chunk(finish_reason="stop")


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


def test_agent_repairs_after_failed_verification(tmp_path):
    provider = _Provider(["短", "## 结论\n这是足够完整且通过验收的答案。"])
    agent = _agent(tmp_path, provider)
    spec = RunSpec(
        goal="输出结论",
        max_steps=3,
        max_repairs=1,
        verification=VerificationSpec(min_chars=20, required_sections=["## 结论"]),
    )

    events = _collect(agent, "开始", spec)
    verification = [event for event in events if event.type == "verification"]
    assert [event.data["passed"] for event in verification] == [False, True]
    assert any(event.type == "repair_started" for event in events)
    assert events[-1].type == "turn_end"
    assert events[-1].data["verified"] is True
    assert events[-1].data["repairs"] == 1
    assert any(message.role == "user" and "未通过验收" in message.content for message in agent.session.messages)


class _BrokenVerifier:
    async def verify(self, text, context):
        raise RuntimeError("boom")


def test_agent_fails_closed_when_verifier_crashes(tmp_path):
    provider = _Provider(["一个答案"])
    agent = _agent(tmp_path, provider, verifier=_BrokenVerifier())
    events = _collect(agent, "开始", RunSpec(goal="测试", max_steps=2, max_repairs=0))
    verification = next(event for event in events if event.type == "verification")
    assert verification.data["passed"] is False
    assert verification.data["checks"][0]["name"] == "verifier_error"
    assert events[-1].data["verified"] is False


def test_agent_stops_at_repair_budget(tmp_path):
    provider = _Provider(["短", "还是短"])
    agent = _agent(tmp_path, provider)
    spec = RunSpec(
        goal="输出结论",
        max_steps=3,
        max_repairs=1,
        verification=VerificationSpec(min_chars=50),
    )

    events = _collect(agent, "开始", spec)
    verification = [event for event in events if event.type == "verification"]
    assert len(verification) == 2
    assert events[-1].data["verified"] is False
    assert events[-1].data["repairs"] == 1


def test_agent_uses_gateway_and_stores_tool_evidence(tmp_path):
    registry = ToolRegistry()

    @registry.tool("查询知识")
    def lookup(query: str) -> str:
        return f"证据：{query} 的答案是 42"

    provider = _Provider(
        [
            ToolCall(id="call_1", name="lookup", arguments='{"query":"生命"}'),
            "答案是 42。",
        ]
    )
    memory = EvidenceStore(tmp_path / "memory")
    agent = Agent(
        provider=provider,
        tools=registry,
        session=Session.new(tmp_path),
        system_prompt="BASE",
        gateway=ToolGateway(registry),
        memory=memory,
    )

    events = _collect(
        agent,
        "查询生命的意义",
        RunSpec(goal="查询生命的意义", allowed_tools=["lookup"], max_steps=3, max_repairs=0),
    )
    assert any(event.type == "tool_result" and "42" in event.data["output"] for event in events)
    evidence = memory.load(agent.session.id)
    assert len(evidence) == 1
    assert evidence[0].source == "lookup"
    assert evidence[0].kind == "tool"


def test_agent_recalls_evidence_into_system_prompt(tmp_path):
    session = Session.new(tmp_path)
    memory = EvidenceStore(tmp_path / "memory")
    memory.add(session.id, "杭州天气是晴天", "weather", tags=["杭州", "天气"])
    provider = _Provider(["答案是晴天。"])
    agent = Agent(
        provider=provider,
        tools=ToolRegistry(),
        session=session,
        system_prompt="BASE",
        memory=memory,
    )

    _collect(agent, "查询杭州天气")
    assert "杭州天气是晴天" in provider.systems[0]
    assert "相关证据记忆" in provider.systems[0]


def test_agent_auto_selects_skill_and_injects_it(tmp_path):
    provider = _Provider(["我们分步来学。"])
    skill = Skill(
        name="tutor",
        description="学习数学",
        body="始终分步讲解并给出例子。",
        path=Path("skills/tutor/SKILL.md"),
    )
    agent = _agent(tmp_path, provider, skills={"tutor": skill}, auto_skill=True)

    events = _collect(agent, "我想学习数学")
    selected = next(event for event in events if event.type == "skill_selected")
    assert selected.data["name"] == "tutor"
    assert "始终分步讲解" in provider.systems[0]
