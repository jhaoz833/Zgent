from __future__ import annotations

from dataclasses import dataclass, field
from typing import AsyncIterator, Protocol

from ..types import Message, ToolCall


class ProviderError(RuntimeError):
    """模型服务不可用、鉴权失败或返回格式异常。"""


@dataclass
class Chunk:
    """Provider 的流式输出单元：文本增量，或一个已完整的工具调用。"""

    text: str = ""
    reasoning: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    finish_reason: str | None = None
    usage: dict[str, int] | None = None


class Provider(Protocol):
    name: str

    def stream(self, messages: list[Message], tools: list[dict]) -> AsyncIterator[Chunk]:
        """按顺序产出 Chunk。文本实时产出，工具调用在完整后一次性产出。"""
        ...
