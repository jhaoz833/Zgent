from __future__ import annotations

import json
from typing import AsyncIterator

from ..providers.base import Chunk
from ..tools.base import ToolRegistry
from ..tools.builtin import build_tools
from ..types import Message

FIXTURES = [
    {"title": "离线资料 A：背景与定义", "url": "https://example.org/a", "snippet": "概念的定义与背景。"},
    {"title": "离线资料 B：方法与证据", "url": "https://example.org/b", "snippet": "方法与证据来源。"},
    {"title": "离线资料 C：争议与限制", "url": "https://example.org/c", "snippet": "适用边界与争议。"},
]

PLAN = {
    "rationale": "先检索候选资料，再逐页抓取，最后整理要点",
    "steps": [
        {
            "id": "s1",
            "goal": "检索候选资料",
            "kind": "tool",
            "tool": "web_search",
            "args": {"query": "离线示例任务"},
            "depends_on": [],
            "expected": "候选来源列表",
        },
        {
            "id": "s2",
            "goal": "整理已抓取来源",
            "kind": "think",
            "depends_on": ["s1"],
            "expected": "要点清单",
        },
    ],
}

REPORT = """# 离线验证报告

## 结论
这次运行的目标不是产出一份真实研究报告，而是证明任务编排链路可以完整跑通：规划被结构化保存、工具调用经过网关、来源只能来自实际抓取、最终报告必须通过确定性验收。依照三份离线资料，可以给出的结论是：只有在资料 A 给出定义、资料 B 给出证据、资料 C 说明边界的条件下，结论才成立；缺少任何一份，结论的适用范围都需要重新确认。这个结论不依赖模型自评，而依赖报告里的链接能否回溯到抓取记录。

## 关键发现
- 资料 A 提供了概念的背景与定义，是整条证据链的起点。
- 资料 B 给出了方法路径与证据来源，让结论可以被复核。
- 资料 C 指出了样本与范围的限制，避免把局部结论当成普遍规律。
- 三份资料组合后形成一条可追溯的证据链，而不是单一来源的断言。
- 任何未在抓取记录中出现的链接，都会被验收器判定为不可信。

## 来源
- [离线资料 A：背景与定义](https://example.org/a)
- [离线资料 B：方法与证据](https://example.org/b)
- [离线资料 C：争议与限制](https://example.org/c)
"""


class ScriptedProvider:
    """离线脚本化 Provider：用固定响应证明编排链路，不依赖任何模型。"""

    name = "scripted"

    async def stream(self, messages: list[Message], tools: list[dict]) -> AsyncIterator[Chunk]:
        system = messages[0].content if messages else ""
        for char in self._reply(system):
            yield Chunk(text=char)
        yield Chunk(finish_reason="stop")

    def _reply(self, system: str) -> str:
        if "[ZGENT:PLANNER]" in system:
            return json.dumps(PLAN, ensure_ascii=False)
        if "[ZGENT:WRITER]" in system or "[ZGENT:REPAIR]" in system:
            return REPORT
        if "[ZGENT:WORKER]" in system:
            return "候选资料覆盖背景、方法与限制三类信息，可以进入逐页抓取。"
        return "（脚本化模式）"


def build_offline_registry() -> ToolRegistry:
    registry = build_tools()

    @registry.tool("检索网页（离线模拟）")
    async def web_search(query: str, limit: int = 5) -> str:
        return json.dumps(FIXTURES[:limit], ensure_ascii=False)

    @registry.tool("抓取网页正文（离线模拟）")
    async def fetch(url: str, max_chars: int = 4000) -> str:
        for item in FIXTURES:
            if item["url"] == url:
                body = f"{item['title']}\n\n这是离线示例正文，用于验证任务编排与验收链路，不代表真实结论。"
                return (body * 4)[:max_chars]
        raise ValueError(f"离线数据中没有 {url}")

    return registry
