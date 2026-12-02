from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# 事件流是内核与所有前端之间的唯一契约。
# CLI 消费它；以后 Web / 语音 / 游戏面板接 SSE 时，序列化的还是同一批事件。
EVENT_TYPES = (
    "turn_start",  # 一轮开始
    "text_delta",  # 模型文本增量
    "tool_call",   # 即将执行的工具调用
    "tool_result", # 工具返回
    "notice",      # 内核提示（如达到步数上限）
    "error",       # 可恢复错误
    "turn_end",    # 一轮结束
)


@dataclass
class Event:
    type: str
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"type": self.type, "data": self.data}
