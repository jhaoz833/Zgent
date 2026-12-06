"""档位 / 权限 / 计划模式、项目注册表与多项目路由的行为约定。"""

from __future__ import annotations

import asyncio
import json
import threading
from pathlib import Path
from urllib.request import Request, urlopen

from zgent.config import Config
from zgent.loop import Agent
from zgent.memory.session import Session
from zgent.modes import (
    DEFAULT_EFFORT,
    DEFAULT_PERMISSION,
    DEFAULT_RUN_MODE,
    EFFORT_LEVELS,
    PERMISSION_MODES,
    RUN_MODES,
    allowed_tools_for_mode,
    effort_budget,
    effort_reasoning,
    normalize_effort,
    normalize_permission,
    normalize_run_mode,
    plan_prompt,
)
from zgent.projects import ProjectRegistry, default_name, project_id_for, sanitize_name
from zgent.providers.base import Chunk
from zgent.providers.openai_compat import OpenAICompatProvider
from zgent.server import ZgentServer
from zgent.tools.base import ToolRegistry
from zgent.tools.gateway import ToolGateway
from zgent.types import ToolCall


# --------------------------------------------------------------------- 档位


def test_effort_normalizes_and_scales_budget():
    assert normalize_effort("HIGH") == "high"
    assert normalize_effort("不存在的档位") == DEFAULT_EFFORT
    assert normalize_effort(None) == DEFAULT_EFFORT
    assert effort_budget("low") < effort_budget("medium") < effort_budget("max")
    assert effort_budget("medium") == 1.0
    # 档位越高，给模型的思考空间越大
    assert effort_reasoning("low") == "low"
    assert effort_reasoning("max") == "high"


def test_permission_and_run_mode_normalize():
    assert normalize_permission("SMART") == "smart"
    assert normalize_permission("???") == DEFAULT_PERMISSION
    assert normalize_run_mode("PLAN") == "plan"
    assert normalize_run_mode("???") == DEFAULT_RUN_MODE


def test_plan_mode_hides_side_effect_tools():
    all_tools = ["read_file", "write_file", "run_command", "search_files"]
    assert allowed_tools_for_mode("act", all_tools) == all_tools
    allowed = allowed_tools_for_mode("plan", all_tools)
    assert "write_file" not in allowed
    assert "run_command" not in allowed
    assert "read_file" in allowed
    assert plan_prompt("plan")
    assert plan_prompt("act") == ""


def test_gateway_permission_modes():
    from zgent.tools.gateway import ToolPolicy

    high = ToolPolicy(risk="high", requires_approval=True)
    medium = ToolPolicy(risk="medium", requires_approval=True, side_effect=True)
    low = ToolPolicy(risk="low")

    gateway = ToolGateway.__new__(ToolGateway)
    gateway.approval_mode = "ask"
    gateway.policies = {}
    assert gateway.needs_approval(high) and gateway.needs_approval(medium)

    gateway.approval_mode = "smart"
    assert gateway.needs_approval(high)
    assert not gateway.needs_approval(medium)
    assert not gateway.needs_approval(low)

    gateway.approval_mode = "auto"
    assert not gateway.needs_approval(high)


# ------------------------------------------------------------------- 项目


def test_project_registry_roundtrip(tmp_path: Path):
    registry = ProjectRegistry.load(tmp_path)
    project = registry.add(tmp_path / "demo", "演示")
    assert project.name == "演示"
    assert registry.get(project.id) is project
    registry.set_active(project.id)
    registry.save()

    reloaded = ProjectRegistry.load(tmp_path)
    assert len(reloaded.projects) == 1
    assert reloaded.active_id == project.id
    assert reloaded.active is not None
    assert reloaded.active.name == "演示"

    # 同一个目录永远得到同一个 id
    assert project_id_for(tmp_path / "demo") == project.id
    assert registry.remove(project.id)
    assert registry.get(project.id) is None


def test_project_registry_marks_missing_directories(tmp_path: Path):
    import shutil

    registry = ProjectRegistry.load(tmp_path)
    target = tmp_path / "gone"
    target.mkdir()
    registry.add(target)
    registry.save()
    assert not registry.list()[0].missing

    shutil.rmtree(target, ignore_errors=True)
    assert registry.list()[0].missing


def test_project_name_helpers(tmp_path: Path):
    assert default_name(tmp_path) == tmp_path.name
    assert sanitize_name("a/b:c") == "abc"
    assert sanitize_name("") == "未命名项目"


# ----------------------------------------------------------------- 配置派生


def test_for_project_inherits_settings_when_target_has_none(tmp_path: Path):
    base = Config(
        workspace=tmp_path,
        provider="mock",
        model="demo-model",
        context_tokens=4096,
        send_reasoning_effort=True,
    )
    other = tmp_path / "other"
    other.mkdir()
    derived = base.for_project(other)
    assert derived.provider == "mock"
    assert derived.model == "demo-model"
    assert derived.context_tokens == 4096
    assert derived.send_reasoning_effort is True
    # 状态仍然各归各的项目
    assert derived.state_dir == other / ".zgent"
    assert derived.app_state_dir == base.app_state_dir

    # 目标项目自己有配置时，以它为准
    settings = other / ".zgent" / "settings.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(json.dumps({"model": "own-model"}), encoding="utf-8")
    again = base.for_project(other)
    assert again.model == "own-model"


# ----------------------------------------------------------------- provider


def test_with_effort_does_not_mutate_original():
    provider = OpenAICompatProvider(
        "http://localhost:1234/v1", "key", "model", send_reasoning_effort=True
    )
    derived = provider.with_effort("high")
    assert derived is not provider
    assert derived.reasoning_effort == "high"
    assert provider.reasoning_effort is None
    assert derived.send_reasoning_effort is True


# ------------------------------------------------------------------ 服务端


def _start(tmp_path: Path) -> tuple[ZgentServer, str]:
    config = Config(workspace=tmp_path, provider="mock")
    server = ZgentServer(("127.0.0.1", 0), config)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def _get_json(base: str, path: str) -> dict:
    with urlopen(base + path, timeout=20) as response:
        return json.loads(response.read())


def _post_json(base: str, path: str, payload: dict) -> dict:
    request = Request(
        base + path,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=20) as response:
        return json.loads(response.read())


def _delete(base: str, path: str) -> dict:
    request = Request(base + path, method="DELETE")
    with urlopen(request, timeout=20) as response:
        return json.loads(response.read())


def test_modes_endpoint_exposes_all_three_knobs(tmp_path: Path):
    server, base = _start(tmp_path)
    try:
        data = _get_json(base, "/api/modes")
        assert [item["value"] for item in data["efforts"]] == list(EFFORT_LEVELS)
        assert [item["value"] for item in data["permissions"]] == list(PERMISSION_MODES)
        assert [item["value"] for item in data["run_modes"]] == list(RUN_MODES)
        assert data["defaults"]["effort"] == DEFAULT_EFFORT
        assert data["defaults"]["permission"] == DEFAULT_PERMISSION
        assert data["defaults"]["run_mode"] == DEFAULT_RUN_MODE
        # 每个选项都带一句人话解释，前端直接显示
        assert all(item["hint"] for item in data["permissions"])
    finally:
        server.shutdown()
        server.server_close()


def test_projects_can_be_added_switched_and_removed(tmp_path: Path):
    server, base = _start(tmp_path)
    try:
        listing = _get_json(base, "/api/projects")
        assert listing["projects"], "启动目录应该自动成为第一个项目"
        first = listing["projects"][0]
        assert first["active"] is True

        other = tmp_path / "other"
        other.mkdir()
        added = _post_json(base, "/api/projects", {"path": str(other), "name": "另一个项目"})
        new_id = added["project"]["id"]
        assert added["project"]["name"] == "另一个项目"
        assert len(added["projects"]) == 2

        switched = _post_json(base, "/api/projects/activate", {"id": new_id})
        assert switched["project"]["id"] == new_id
        assert switched["active"] == new_id

        # 激活后新项目有了自己的状态目录
        assert (other / ".zgent").is_dir()

        bootstrap = _get_json(base, f"/api/bootstrap?project={new_id}")
        assert bootstrap["project"]["id"] == new_id
        assert bootstrap["workspace"] == str(other)

        removed = _delete(base, f"/api/projects/{new_id}")
        assert removed["removed"] == new_id
        assert all(row["id"] != new_id for row in removed["projects"])
    finally:
        server.shutdown()
        server.server_close()


def test_projects_have_separate_sessions(tmp_path: Path):
    server, base = _start(tmp_path)
    try:
        other = tmp_path / "other"
        other.mkdir()
        added = _post_json(base, "/api/projects", {"path": str(other)})
        new_id = added["project"]["id"]
        old_id = first_id(base)

        _sse_events(base, {"text": "现在几点？", "project": old_id})
        _sse_events(base, {"text": "现在几点？", "project": new_id})

        first_sessions = _get_json(base, f"/api/sessions?project={old_id}")["sessions"]
        second_sessions = _get_json(base, f"/api/sessions?project={new_id}")["sessions"]
        assert len(first_sessions) == 1
        assert len(second_sessions) == 1
        assert first_sessions[0]["id"] != second_sessions[0]["id"]
        # 各自落在自己的 .zgent/sessions 下，互不串台
        assert (tmp_path / ".zgent" / "sessions").is_dir()
        assert (other / ".zgent" / "sessions").is_dir()
    finally:
        server.shutdown()
        server.server_close()


def _sse_events(base: str, payload: dict) -> list[dict]:
    request = Request(
        base + "/api/chat",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    events: list[dict] = []
    with urlopen(request, timeout=60) as response:
        for raw in response:
            line = raw.decode("utf-8").strip()
            if line.startswith("data:"):
                events.append(json.loads(line[5:].strip()))
    return events


def first_id(base: str) -> str:
    return _get_json(base, "/api/projects")["projects"][0]["id"]


# ------------------------------------------------- 标准件真的作用到运行上


class _StubProvider:
    """记录每次请求拿到的工具清单，用来验证"计划模式不给模型写工具"。"""

    name = "stub"

    def __init__(self, text="好的", call=None):
        self.text = text
        self.call = call
        self.seen: list[list[str]] = []
        self.calls = 0

    async def stream(self, messages, tools):
        self.calls += 1
        self.seen.append([schema.get("function", {}).get("name") for schema in tools])
        if self.call is not None and self.calls == 1:
            yield Chunk(tool_calls=[self.call], finish_reason="tool_calls")
        else:
            yield Chunk(text=self.text)
        yield Chunk(finish_reason="stop")


def _agent(tmp_path: Path, provider, **kwargs):
    registry = ToolRegistry()

    @registry.tool("写一个文件")
    def write_file(path: str, content: str) -> str:
        return "已写入"

    @registry.tool("读一个文件")
    def read_file(path: str) -> str:
        return "内容"

    return Agent(
        provider=provider,
        tools=registry,
        session=Session.new(tmp_path),
        system_prompt="BASE",
        gateway=ToolGateway(registry),
        max_steps=10,
        **kwargs,
    )


def _collect(agent, prompt):
    async def run():
        return [event async for event in agent.run(prompt)]

    return asyncio.run(run())


def test_effort_scales_execution_budget(tmp_path: Path):
    low = _agent(tmp_path / "low", _StubProvider(), effort="low")
    start = next(e for e in _collect(low, "做点事") if e.type == "turn_start")
    assert start.data["effort"] == "low"
    assert start.data["max_steps"] == 5  # 10 步 × 0.5 倍

    medium = _agent(tmp_path / "mid", _StubProvider(), effort="medium")
    start = next(e for e in _collect(medium, "做点事") if e.type == "turn_start")
    assert start.data["max_steps"] == 10


def test_plan_mode_hides_write_tools_from_the_model(tmp_path: Path):
    provider = _StubProvider()
    agent = _agent(tmp_path, provider, run_mode="plan")
    _collect(agent, "调研一下")
    names = provider.seen[0]
    assert "write_file" not in names
    assert "read_file" in names


def test_readonly_permission_blocks_side_effect_tools(tmp_path: Path):
    call = ToolCall(id="c1", name="write_file", arguments='{"path": "a.txt", "content": "x"}')
    provider = _StubProvider(call=call)
    agent = _agent(tmp_path, provider, permission="readonly")
    events = _collect(agent, "写个文件")
    result = next(e for e in events if e.type == "tool_result")
    assert "只读模式" in result.data["output"]


def test_chat_applies_ui_standard_parts(tmp_path: Path):
    """界面上选的档位 / 权限 / 模式必须真的作用到这一轮运行。"""
    server, base = _start(tmp_path)
    try:
        events = _sse_events(base, {
            "text": "现在几点？",
            "effort": "max",
            "permission": "auto",
            "run_mode": "plan",
        })
        start = next(event for event in events if event["type"] == "turn_start")
        assert start["data"]["effort"] == "max"
        assert start["data"]["permission"] == "auto"
        assert start["data"]["run_mode"] == "plan"
    finally:
        server.shutdown()
        server.server_close()

