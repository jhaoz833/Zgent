"""运行中插话（steering）：step 边界注入、意图局部更新与空闲拒绝。"""

from __future__ import annotations

import asyncio
import json
import threading
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from zgent.config import Config
from zgent.providers.base import Chunk
from zgent.server import ZgentServer
from zgent.types import ToolCall


class _SteerAwareProvider:
    """没看到插话就继续调一个只读工具，看到后按引导收尾。

    用工具步而不是固定等待，保证插话无论落在哪一步，都能在后续 step 被看到。
    """

    name = "stub"

    def __init__(self) -> None:
        self.calls = 0

    async def stream(self, messages, tools):
        self.calls += 1
        seen = any(
            "改用 B 方案" in (getattr(message, "content", "") or "")
            for message in messages
            if getattr(message, "role", "") == "user"
        )
        if seen:
            yield Chunk(text="已按引导调整为 B。")
        elif self.calls >= 6:
            yield Chunk(text="没有收到插话。")
        else:
            # 留出一个真实的时间窗，让测试线程能在本轮结束前把插话投进来；
            # 否则瞬时工具会让整轮在 POST 到达之前就跑完。
            await asyncio.sleep(0.4)
            yield Chunk(
                tool_calls=[ToolCall(id=f"call{self.calls}", name="now", arguments="{}")],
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
        try:
            body = json.loads(exc.read() or b"{}")
        except json.JSONDecodeError:
            body = {}
        return exc.code, body


def _start(tmp_path: Path, provider) -> tuple[ZgentServer, threading.Thread, str]:
    config = Config(workspace=tmp_path, provider="mock", intent_panel=False, max_steps=8)
    server = ZgentServer(("127.0.0.1", 0), config)
    server.state.provider = provider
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


def test_steer_reaches_next_step(tmp_path: Path):
    server, thread, base = _start(tmp_path, _SteerAwareProvider())
    session = _new_session(base)
    events: list[dict] = []
    posted: dict = {}
    once = threading.Lock()

    def on_event(event: dict) -> None:
        if event["type"] != "tool_call":
            return
        with once:
            if posted:
                return
            status, data = _post(base, "/api/steer", {"session": session, "text": "改用 B 方案"})
            posted.update({"status": status, **data})

    try:
        worker = _reader(base, session, events, on_event)
        worker.join(timeout=90)
        assert not worker.is_alive(), "插话后 SSE 流没有结束"

        assert posted.get("status") == 200, posted
        assert posted.get("queued") is True

        kinds = [event["type"] for event in events]
        assert "steer_applied" in kinds, "没有收到 steer_applied 事件"

        applied = next(event for event in events if event["type"] == "steer_applied")
        assert applied["data"]["text"] == "改用 B 方案"

        # 插话的意图读数：规则版、摘要带引导前缀、主线沿用本轮主线。
        turn_intent = next(
            event for event in events
            if event["type"] == "intent" and event["data"]["status"] == "ready"
        )
        steer_intent = next(
            event for event in events
            if event["type"] == "intent" and event["data"]["status"] == "steer"
        )
        reading = steer_intent["data"]["reading"]
        assert reading["summary"].startswith("运行中引导：")
        assert reading["thread"] == turn_intent["data"]["reading"]["thread"]
        assert reading["dimensions"] == []
        assert reading["options"] == []

        messages = server.state.load_session(session).messages
        assistant_text = "".join(
            message.content for message in messages if message.role == "assistant"
        )
        assert "已按引导调整为 B" in assistant_text, assistant_text

        # 插话必须落在工具结果之后，不能插进 tool_calls 与 tool 配对中间。
        steer_index = next(
            index for index, message in enumerate(messages)
            if message.role == "user" and "运行中插话" in message.content
        )
        assert any(
            message.role == "tool" for message in messages[:steer_index]
        ), "插话出现在任何工具结果之前"
        for index, message in enumerate(messages):
            if message.role == "assistant" and message.tool_calls:
                assert index + 1 < len(messages), "tool_calls 后缺少 tool 结果"
                assert messages[index + 1].role == "tool"

        assert not server.state.running
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_steer_rejects_idle_session(tmp_path: Path):
    server, thread, base = _start(tmp_path, _SteerAwareProvider())
    session = _new_session(base)

    try:
        status, data = _post(base, "/api/steer", {"session": session, "text": "改用 B 方案"})
        assert status == 409
        assert data.get("code") == "not_running"

        status, data = _post(base, "/api/steer", {"session": session, "text": "   "})
        assert status == 400
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
