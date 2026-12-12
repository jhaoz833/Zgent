from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# 事件流是内核与所有前端之间的唯一契约。
# CLI 消费它；Web / 语音 / 面板接 SSE 时，序列化的还是同一批事件。
EVENT_TYPES = (
    "turn_start",      # 一轮开始
    "intent",          # 意图读数：先给规则版，模型版完成后再覆盖一次
    "steer_applied",   # 运行中插话已注入，下一步模型可见
    "text_delta",      # 模型文本增量
    "reasoning_delta",  # 模型推理过程增量（服务返回 reasoning_content 时才有）
    "tool_call",       # 即将执行的工具调用
    "tool_result",     # 工具返回
    "approval_required",  # 需要用户批准才能执行
    "approval_resolved",  # 用户已给出批准结论
    "todo_updated",    # 任务清单变化
    "workspace_changed",  # 工作区文件可能发生变化
    "skill_selected",  # 自动选择能力包
    "verification",    # 独立验收结果
    "repair_started",  # 开始有界修复
    "context_compacted",  # 上下文被裁剪/压缩
    "usage",           # 本轮 token 用量
    "notice",          # 内核提示（如达到步数上限）
    "error",           # 可恢复错误
    "turn_end",        # 一轮结束
)


@dataclass
class Event:
    type: str
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"type": self.type, "data": self.data}
