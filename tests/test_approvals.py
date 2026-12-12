"""审批链路回归：连续审批、超时、拒绝、取消与并发会话隔离。

用例直接打到真实 HTTP 服务（SSE + 审批 POST），锁定前端依赖的事件顺序
与状态收口；不依赖浏览器，也不依赖真实模型。
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from zgent.config import Config
from zgent.providers.base import Chunk
from zgent.server import ZgentServer
from zgent.types import ToolCall

COMMAND = 'python -c "print(1)"'


class _CommandOnceProvider:
    """最后一条消息是用户消息就请求一次 run_command，否则收尾。

    按会话各自推进，不依赖全局轮次，能同时驱动两个并发会话。
    """

    name = "stub"

    async def stream(self, messages, tools):
        last_role = getattr(messages[-1], "role", "") if messages else ""
        if last_role == "tool":
            yield Chunk(text="命令处理完毕。")
        else:
            yield Chunk(
                tool_calls=[ToolCall(
                    id=f"call{len(messages)}",
                    name="run_command",
                    arguments=json.dumps({"command": COMMAND}),
                )],
                finish_reason="tool_calls",
            )
        yield Chunk(finish_reason="stop")


class _TwoCommandProvider(_CommandOnceProvider):
    """一轮内连续请求两次 run_command，用来验证两张审批卡各自闭环。"""

    async def stream(self, messages, tools):
        tool_turns = sum(1 for message in messages if getattr(message, "role", "") == "tool")
        if tool_turns >= 2:
            yield Chunk(text="两条命令处理完毕。")
        else:
            yield Chunk(
                tool_calls=[ToolCall(
                    id=f"call{len(messages)}",
                    name="run_command",
                    arguments=json.dumps({"command": COMMAND}),
                )],
                finish_reason="tool_calls",
            )
        yield Chunk(finish_reason="stop")


def _post(base: str, path: str, payload: dict) -> tuple[int, dict]:
    request = Request(
        base + path,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urlopen(request, timeout=30) as response:
            return response.status, json.loads(response.read() or b"{}")
    except HTTPError as exc:
        return exc.code, {}


def _start(tmp_path: Path, provider=None) -> tuple[ZgentServer, threading.Thread, str]:
    config = Config(workspace=tmp_path, provider="mock", intent_panel=False)
    server = ZgentServer(("127.0.0.1", 0), config)
    server.state.provider = provider or _CommandOnceProvider()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    with urlopen(base + "/api/bootstrap", timeout=15) as response:
        json.loads(response.read())
    return server, thread, base


def _new_session(base: str) -> str:
    status, data = _post(base, "/api/session", {})
    assert status == 200, data
    return data["session"]


def _reader(base: str, session: str, events: list[dict], on_event=None) -> threading.Thread:
    def run() -> None:
        request = Request(
            base + "/api/chat",
            data=json.dumps({"text": "跑一下", "session": session}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with urlopen(request, timeout=120) as response:
            for raw in response:
                line = raw.decode("utf-8").strip()
                if not line.startswith("data:"):
                    continue
                event = json.loads(line[5:])
                events.append(event)
                if on_event is not None:
                    on_event(event)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread


def _approvals(events: list[dict]) -> list[dict]:
    return [event for event in events if event["type"] == "approval_required"]


def _resolved(events: list[dict]) -> list[dict]:
    return [event for event in events if event["type"] == "approval_resolved"]


def test_two_sequential_approvals_both_resolve(tmp_path: Path):
    """一轮里连续两次需要审批的工具调用：两张卡各自拿到独立的审批 id。"""
    server, thread, base = _start(tmp_path, _TwoCommandProvider())
    session = _new_session(base)
    events: list[dict] = []

    def on_event(event: dict) -> None:
        if event["type"] == "approval_required":
            _post(base, f"/api/approvals/{event['data']['id']}", {"approved": True})

    try:
        worker = _reader(base, session, events, on_event)
        worker.join(timeout=60)
        assert not worker.is_alive(), "SSE 流没有在限定时间内结束"

        pending = _approvals(events)
        resolved = _resolved(events)
        assert len(pending) == 2, "应该出现两次审批"
        assert len({event["data"]["id"] for event in pending}) == 2, "审批 id 必须唯一"
        assert [event["data"]["approved"] for event in resolved] == [True, True]
        assert all(event["data"].get("reason") == "approved" for event in resolved)
        results = [event for event in events if event["type"] == "tool_result"]
        assert len(results) == 2
        assert all("错误" not in event["data"]["output"] for event in results)
        assert events[-1]["type"] == "turn_end"
        assert not server.state.approvals
        assert not server.state.running
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_approval_timeout_auto_denies_and_run_continues(tmp_path: Path, monkeypatch):
    """不响应审批：超时自动拒绝，会话继续跑完，不挂死。"""
    monkeypatch.setattr("zgent.server.APPROVAL_TIMEOUT", 0.4)
    server, thread, base = _start(tmp_path)
    session = _new_session(base)
    events: list[dict] = []

    try:
        worker = _reader(base, session, events)
        worker.join(timeout=60)
        assert not worker.is_alive(), "审批超时后 SSE 流没有结束"

        resolved = _resolved(events)
        assert len(resolved) == 1
        assert resolved[0]["data"]["approved"] is False
        assert resolved[0]["data"]["reason"] == "timeout"
        results = [event for event in events if event["type"] == "tool_result"]
        assert results and "未获批准" in results[0]["data"]["output"]
        assert events[-1]["type"] == "turn_end"
        assert not server.state.approvals
        assert not server.state.running
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_denied_approval_returns_error_and_run_continues(tmp_path: Path):
    """拒绝审批：工具不执行，错误回给模型，会话继续到收尾。"""
    server, thread, base = _start(tmp_path)
    session = _new_session(base)
    events: list[dict] = []

    def on_event(event: dict) -> None:
        if event["type"] == "approval_required":
            _post(base, f"/api/approvals/{event['data']['id']}", {"approved": False})

    try:
        worker = _reader(base, session, events, on_event)
        worker.join(timeout=60)
        assert not worker.is_alive(), "拒绝审批后 SSE 流没有结束"

        resolved = _resolved(events)
        assert len(resolved) == 1
        assert resolved[0]["data"]["approved"] is False
        assert resolved[0]["data"]["reason"] == "denied"
        results = [event for event in events if event["type"] == "tool_result"]
        assert results and "未获批准" in results[0]["data"]["output"]
        assert events[-1]["type"] == "turn_end"
        assert not server.state.approvals
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_cancel_during_approval_ends_run_and_clears_state(tmp_path: Path):
    """审批等待中点停止：审批作废、状态清空、流以 run_cancelled 结束。"""
    server, thread, base = _start(tmp_path)
    session = _new_session(base)
    events: list[dict] = []
    waiting = threading.Event()

    def on_event(event: dict) -> None:
        if event["type"] == "approval_required":
            waiting.set()

    try:
        worker = _reader(base, session, events, on_event)
        assert waiting.wait(timeout=20), "没有等到审批请求"
        status, data = _post(base, "/api/cancel", {"session": session})
        assert status == 200 and data.get("cancelled") is True, data

        worker.join(timeout=30)
        assert not worker.is_alive(), "取消后 SSE 流没有结束"

        kinds = [event["type"] for event in events]
        assert "run_cancelled" in kinds
        # 取消必须真的停住：不能把审批当作「拒绝」后继续跑工具。
        assert "tool_result" not in kinds
        resolved = _resolved(events)
        assert resolved and resolved[0]["data"]["reason"] == "cancelled"
        assert not server.state.approvals
        assert not server.state.running
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_ending_one_session_keeps_other_pending_approval(tmp_path: Path):
    """同一工作区两个会话并行：停掉一个，不能作废另一个的待审批。"""
    server, thread, base = _start(tmp_path)
    session_a = _new_session(base)
    session_b = _new_session(base)
    events_a: list[dict] = []
    events_b: list[dict] = []
    waiting_a = threading.Event()
    waiting_b = threading.Event()

    def watch_a(event: dict) -> None:
        if event["type"] == "approval_required":
            waiting_a.set()

    def watch_b(event: dict) -> None:
        if event["type"] == "approval_required":
            waiting_b.set()

    try:
        worker_a = _reader(base, session_a, events_a, watch_a)
        assert waiting_a.wait(timeout=20), "会话 A 没有等到审批"

        worker_b = _reader(base, session_b, events_b, watch_b)
        assert waiting_b.wait(timeout=20), "会话 B 没有等到审批"

        approval_b = _approvals(events_b)[0]["data"]["id"]
        assert approval_b in server.state.approvals

        status, data = _post(base, "/api/cancel", {"session": session_a})
        assert status == 200 and data.get("cancelled") is True, data
        worker_a.join(timeout=30)
        assert not worker_a.is_alive(), "会话 A 取消后没有结束"

        # 关键断言：A 的收尾不能把 B 还在等待的审批 future 一起清掉。
        assert approval_b in server.state.approvals, "并发会话的待审批被误清"

        status, data = _post(base, f"/api/approvals/{approval_b}", {"approved": True})
        assert status == 200, data

        worker_b.join(timeout=60)
        assert not worker_b.is_alive(), "会话 B 没有在限定时间内结束"
        assert _resolved(events_b)[0]["data"]["approved"] is True
        assert events_b[-1]["type"] == "turn_end"
        assert not server.state.approvals
        assert not server.state.running
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
