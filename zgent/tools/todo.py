"""任务清单工具：让模型把目标拆成可勾选的步骤，前端实时展示进度。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .base import ToolRegistry

STATUSES = ("pending", "in_progress", "completed")
_MARKERS = {
    "[ ]": "pending",
    "[~]": "in_progress",
    "[-]": "in_progress",
    "[x]": "completed",
    "[X]": "completed",
}
MAX_ITEMS = 40


@dataclass
class TodoItem:
    content: str
    status: str = "pending"

    def to_dict(self) -> dict[str, str]:
        return {"content": self.content, "status": self.status}


@dataclass
class TodoList:
    """一次运行内的计划清单。version 变化即代表内容变化，供内核发事件。"""

    items: list[TodoItem] = field(default_factory=list)
    version: int = 0

    def replace(self, plan: str) -> list[TodoItem]:
        items: list[TodoItem] = []
        for raw in str(plan or "").splitlines():
            line = raw.strip().lstrip("-*+").strip()
            if not line:
                continue
            status = "pending"
            for marker, value in _MARKERS.items():
                if line.startswith(marker):
                    status = value
                    line = line[len(marker) :].strip()
                    break
            if line:
                items.append(TodoItem(line[:200], status))
            if len(items) >= MAX_ITEMS:
                break
        if not items:
            raise ValueError("计划不能为空，每行写一个任务")
        self.items = items
        self.version += 1
        return items

    def update(self, index: int, status: str) -> TodoItem:
        if not 1 <= index <= len(self.items):
            raise ValueError(f"序号超出范围：1–{len(self.items)}")
        if status not in STATUSES:
            raise ValueError(f"状态必须是 {', '.join(STATUSES)} 之一")
        item = self.items[index - 1]
        item.status = status
        self.version += 1
        return item

    def to_dict(self) -> dict[str, Any]:
        done = sum(1 for item in self.items if item.status == "completed")
        return {
            "version": self.version,
            "total": len(self.items),
            "completed": done,
            "items": [item.to_dict() for item in self.items],
        }

    def render(self) -> str:
        if not self.items:
            return "（暂无任务清单）"
        marks = {"pending": "[ ]", "in_progress": "[~]", "completed": "[x]"}
        return "\n".join(
            f"{index}. {marks[item.status]} {item.content}"
            for index, item in enumerate(self.items, 1)
        )


def register_todo_tools(registry: ToolRegistry, todos: TodoList) -> None:
    @registry.tool(
        "创建或重写任务清单。plan 每行一个任务，可选前缀 [ ] 待办 / [~] 进行中 / [x] 已完成。"
        "接到多步任务时先列计划，再逐步执行并更新状态。"
    )
    def todo_write(plan: str) -> str:
        todos.replace(plan)
        return f"已更新任务清单（{len(todos.items)} 项）：\n{todos.render()}"

    @registry.tool("把任务清单中第 index 项标记为 pending / in_progress / completed")
    def todo_update(index: int, status: str) -> str:
        item = todos.update(index, status)
        return f"第 {index} 项已标记为 {item.status}：{item.content}"
