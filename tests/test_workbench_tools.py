from __future__ import annotations

import asyncio
import json
import threading
import time
from pathlib import Path
from urllib.request import Request, urlopen

import pytest

from zgent.config import Config
from zgent.loop import Agent
from zgent.memory.session import Session
from zgent.providers.base import Chunk
from zgent.server import ZgentServer
from zgent.tools.builtin import build_tools
from zgent.tools.gateway import ToolGateway
from zgent.tools.todo import TodoList
from zgent.types import Message, ToolCall


class _Provider:
    name = "stub"

    def __init__(self, responses):
        self.responses = iter(responses)

    async def stream(self, messages, tools):
        response = next(self.responses)
        if isinstance(response, ToolCall):
            yield Chunk(tool_calls=[response], finish_reason="tool_calls")
        else:
            yield Chunk(text=response)
        yield Chunk(finish_reason="stop")


def _call(registry, name, args):
    return asyncio.run(registry.invoke(ToolCall(id="1", name=name, arguments=__import__("json").dumps(args))))


def test_todo_tools_parse_markers_and_update_status(tmp_path: Path):
    todos = TodoList()
    registry = build_tools(tmp_path, todos)

    output = _call(registry, "todo_write", {"plan": "[x] 查资料\n[~] 写报告\n[ ] 复核"})
    assert "3 项" in output
    assert [item.status for item in todos.items] == ["completed", "in_progress", "pending"]
    assert todos.to_dict()["completed"] == 1

    _call(registry, "todo_update", {"index": 2, "status": "completed"})
    assert todos.items[1].status == "completed"

    assert "超出范围" in _call(registry, "todo_update", {"index": 9, "status": "completed"})
    assert "状态必须是" in _call(registry, "todo_update", {"index": 1, "status": "done"})
    assert "计划不能为空" in _call(registry, "todo_write", {"plan": "   "})


def test_workspace_tools_roundtrip_and_block_escape(tmp_path: Path):
    registry = build_tools(tmp_path, TodoList())

    assert "已写入" in _call(registry, "write_file", {"path": "notes/a.md", "content": "第一行\n第二行"})
    assert "第一行" in _call(registry, "read_file", {"path": "notes/a.md"})
    assert "notes/" in _call(registry, "list_files", {"path": "."})
    assert "notes/a.md:1" in _call(registry, "search_files", {"query": "第一行"})

    escaped = _call(registry, "read_file", {"path": "../../outside.txt"})
    assert escaped.startswith("错误")
    assert _call(registry, "write_file", {"path": "../escape.txt", "content": "x"}).startswith("错误")


def test_edit_file_replaces_unique_anchor_and_returns_diff(tmp_path: Path):
    registry = build_tools(tmp_path, TodoList())
    _call(registry, "write_file", {"path": "app.py", "content": "value = 1\nother = 2\n"})

    output = _call(registry, "edit_file", {"path": "app.py", "old": "value = 1", "new": "value = 3"})
    assert "已修改 app.py" in output
    assert "-value = 1" in output and "+value = 3" in output
    assert "value = 3" in _call(registry, "read_file", {"path": "app.py"})


def test_edit_file_rejects_missing_duplicate_and_noop(tmp_path: Path):
    registry = build_tools(tmp_path, TodoList())
    _call(registry, "write_file", {"path": "a.py", "content": "x = 1\n"})
    _call(registry, "write_file", {"path": "dup.py", "content": "x\nx\n"})

    assert "找不到" in _call(registry, "edit_file", {"path": "a.py", "old": "x = 9", "new": "x = 2"})
    assert "不唯一" in _call(registry, "edit_file", {"path": "dup.py", "old": "x", "new": "y"})
    assert "没有变化" in _call(registry, "edit_file", {"path": "a.py", "old": "x = 1", "new": "x = 1"})
    assert "不存在" in _call(registry, "edit_file", {"path": "nope.py", "old": "x", "new": "y"})


def test_run_command_reports_exit_code_and_blocks_destructive(tmp_path: Path):
    registry = build_tools(tmp_path, TodoList())

    output = _call(registry, "run_command", {"command": "python -c \"print(1+1)\""})
    assert "退出码 0" in output
    assert "2" in output

    blocked = _call(registry, "run_command", {"command": "rm -rf /"})
    assert "安全策略拦截" in blocked


def test_gateway_requires_approval_for_commands(tmp_path: Path):
    registry = build_tools(tmp_path, TodoList())
    denied = ToolGateway(registry)
    outcome = asyncio.run(denied.invoke("run_command", {"command": "python -c \"print(1)\""}))
    assert outcome.ok is False
    assert "未获批准" in outcome.error

    async def approve(name, args):
        await asyncio.sleep(0)
        return name == "run_command"

    allowed = ToolGateway(registry, approver=approve)
    outcome = asyncio.run(allowed.invoke("run_command", {"command": "python -c \"print(3)\""}))
    assert outcome.ok is True
    assert "3" in outcome.output


def test_agent_emits_todo_and_workspace_events(tmp_path: Path):
    todos = TodoList()
    registry = build_tools(tmp_path, todos)
    provider = _Provider([
        ToolCall(id="c1", name="todo_write", arguments='{"plan":"[~] 写文件"}'),
        ToolCall(id="c2", name="write_file", arguments='{"path":"out.txt","content":"hi"}'),
        "完成。",
    ])
    agent = Agent(
        provider=provider,
        tools=registry,
        session=Session.new(tmp_path),
        system_prompt="BASE",
        gateway=ToolGateway(registry),
        max_steps=4,
        todos=todos,
    )

    async def run():
        return [event async for event in agent.run("写一个文件")]

    events = asyncio.run(run())
    kinds = [event.type for event in events]
    assert "todo_updated" in kinds
    assert "workspace_changed" in kinds
    todo_event = next(event for event in events if event.type == "todo_updated")
    assert todo_event.data["items"][0]["content"] == "写文件"
    assert (tmp_path / "out.txt").read_text(encoding="utf-8") == "hi"


def test_agent_plan_is_visible_in_system_prompt(tmp_path: Path):
    todos = TodoList()
    todos.replace("[ ] 第一步")
    provider = _Provider(["好。"])
    agent = Agent(
        provider=provider,
        tools=build_tools(tmp_path, todos),
        session=Session.new(tmp_path),
        system_prompt="BASE",
        todos=todos,
    )
    captured: list[str] = []

    class _Capture(_Provider):
        async def stream(self, messages, tools):
            captured.append(messages[0].content)
            async for chunk in super().stream(messages, tools):
                yield chunk

    agent.provider = _Capture(["好。"])

    async def run():
        return [event async for event in agent.run("继续")]

    asyncio.run(run())
    assert "当前任务清单" in captured[0]
    assert "第一步" in captured[0]


@pytest.mark.parametrize("tool", ["list_files", "read_file", "write_file", "edit_file", "run_command", "todo_write"])
def test_tool_catalog_marks_risk(tmp_path: Path, tool: str):
    catalog = {row["name"]: row for row in ToolGateway(build_tools(tmp_path, TodoList())).describe()}
    assert tool in catalog
    assert catalog["run_command"]["requires_approval"] is True
    assert catalog["write_file"]["side_effect"] is True
    assert catalog["edit_file"]["side_effect"] is True


class _CommandProvider:
    """第一轮请求执行命令，第二轮收尾，用来驱动服务端的审批回路。"""

    name = "stub"

    def __init__(self) -> None:
        self.turns = 0

    async def stream(self, messages, tools):
        self.turns += 1
        if self.turns == 1:
            yield Chunk(
                tool_calls=[ToolCall(id="c1", name="run_command", arguments='{"command": "python -c \\"print(7)\\""}')],
                finish_reason="tool_calls",
            )
        else:
            yield Chunk(text="命令已执行。")
        yield Chunk(finish_reason="stop")


class _SlowProvider:
    """持续吐字，用来验证跨线程取消。"""

    name = "slow"

    async def stream(self, messages, tools):
        for _ in range(100):
            await asyncio.sleep(0.05)
            yield Chunk(text="…")
        yield Chunk(finish_reason="stop")


def test_server_exports_session_markdown(tmp_path: Path):
    server = ZgentServer(("127.0.0.1", 0), Config(workspace=tmp_path, provider="mock"))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        with urlopen(base + "/api/bootstrap") as response:
            session_id = json.loads(response.read())["session"]

        session = server.state.session(session_id)
        session.append(Message(role="user", content="你好"))
        session.append(Message(role="assistant", content="在的"))

        with urlopen(f"{base}/api/sessions/{session_id}/export") as response:
            body = response.read().decode("utf-8")
            disposition = response.headers.get("Content-Disposition") or ""

        assert "## 用户" in body
        assert "## Zgent" in body
        assert "在的" in body
        assert session_id in disposition
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_server_cancels_running_task(tmp_path: Path):
    server = ZgentServer(("127.0.0.1", 0), Config(workspace=tmp_path, provider="mock"))
    server.state.provider = _SlowProvider()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def post(path: str, payload: dict) -> dict:
        request = Request(
            base + path,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urlopen(request) as response:
                return json.loads(response.read())
        except Exception as exc:  # 404 也当失败处理
            return {"error": str(exc)}

    events: list[dict] = []

    try:
        with urlopen(base + "/api/bootstrap") as response:
            session_id = json.loads(response.read())["session"]

        def reader() -> None:
            request = Request(
                base + "/api/chat",
                data=json.dumps({"text": "做一个长任务", "session": session_id}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            with urlopen(request) as response:
                for raw in response:
                    line = raw.decode("utf-8").strip()
                    if line.startswith("data:"):
                        events.append(json.loads(line[5:]))

        worker = threading.Thread(target=reader)
        worker.start()

        cancelled = False
        for _ in range(30):
            time.sleep(0.1)
            result = post("/api/cancel", {"session": session_id})
            if result.get("cancelled"):
                cancelled = True
                break

        assert cancelled, "取消接口没有找到正在运行的任务"
        worker.join(timeout=30)
        assert not worker.is_alive(), "取消后 SSE 流没有结束"
        kinds = [event["type"] for event in events]
        assert "run_cancelled" in kinds
        assert not server.state.running
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_server_streams_events_and_resolves_approval(tmp_path: Path):
    # 意图面板默认开启，会先用同一个 provider 跑一次意图分析；这里的 provider
    # 是预设脚本，多消耗一次就会让主循环拿错响应。本测试只验证审批流程，
    # 因此显式关掉意图面板——意图分析本身由 test_intent_panel.py 覆盖。
    config = Config(workspace=tmp_path, provider="mock", intent_panel=False)
    server = ZgentServer(("127.0.0.1", 0), config)
    server.state.provider = _CommandProvider()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    events: list[dict] = []

    def post(path: str, payload: dict) -> None:
        request = Request(
            base + path,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        urlopen(request).read()

    def reader() -> None:
        request = Request(
            base + "/api/chat",
            data=json.dumps({"text": "跑一下"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with urlopen(request) as response:
            for raw in response:
                line = raw.decode("utf-8").strip()
                if not line.startswith("data:"):
                    continue
                event = json.loads(line[5:])
                events.append(event)
                if event["type"] == "approval_required":
                    post(f"/api/approvals/{event['data']['id']}", {"approved": True})

    try:
        worker = threading.Thread(target=reader)
        worker.start()
        worker.join(timeout=60)
        assert not worker.is_alive(), "SSE 流没有在限定时间内结束"

        kinds = [event["type"] for event in events]
        assert "approval_required" in kinds
        assert "approval_resolved" in kinds
        result = next(event for event in events if event["type"] == "tool_result")
        assert "7" in result["data"]["output"]
        resolved = next(event for event in events if event["type"] == "approval_resolved")
        assert resolved["data"]["approved"] is True
        assert events[-1]["type"] == "turn_end"
        assert not server.state.approvals
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
