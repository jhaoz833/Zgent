"""评测专用 Provider 适配器：把 Qwen3 的思考模式关掉。

思考模式会让单次调用从几秒变成一两分钟，在评测预算里既不可复现也跑不完；
`/no_think` 是 Qwen3 官方的软开关，只在本评测进程内生效，不改变产品默认提示词。
"""

from __future__ import annotations

from typing import AsyncIterator

from ..providers.base import Chunk, Provider
from ..types import Message

SUFFIX = "/no_think"


class NoThinkProvider:
    """在 system 消息末尾追加 /no_think。

    system 消息不会被上下文压缩截断，比追加到最后一条 user 消息更稳。
    """

    name = "openai-compat/no-think"

    def __init__(self, inner: Provider) -> None:
        self.inner = inner

    async def stream(self, messages: list[Message], tools: list[dict]) -> AsyncIterator[Chunk]:
        patched = list(messages)
        if patched and patched[0].role == "system":
            head = patched[0]
            patched[0] = Message(
                role="system",
                content=f"{head.content}\n\n{SUFFIX}",
            )
        async for chunk in self.inner.stream(patched, tools):
            yield chunk
