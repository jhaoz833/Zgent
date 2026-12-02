from __future__ import annotations

import asyncio
from typing import AsyncIterator

from ..types import Message, ToolCall
from .base import Chunk


class MockProvider:
    """离线自测用 Provider：第一轮发起一次工具调用，第二轮给出文本。

    用来验证「模型 -> 工具 -> 模型 -> 结束」这条闭环，不消耗任何 API。
    """

    name = "mock"

    def __init__(self, model: str = "mock") -> None:
        self.model = model

    async def stream(self, messages: list[Message], tools: list[dict]) -> AsyncIterator[Chunk]:
        has_tool_result = any(message.role == "tool" for message in messages)

        if not has_tool_result:
            for char in "我先查一下现在几点。":
                await asyncio.sleep(0.01)
                yield Chunk(text=char)
            yield Chunk(
                tool_calls=[ToolCall(id="call_mock_1", name="now", arguments="{}")],
                finish_reason="tool_calls",
            )
            return

        reply = "（Mock 模式）工具调用已闭环。接入真实模型只需改 .env 里的 ZGENT_BASE_URL / ZGENT_MODEL。"
        for char in reply:
            await asyncio.sleep(0.005)
            yield Chunk(text=char)
        yield Chunk(finish_reason="stop")
