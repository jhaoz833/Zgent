from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from .models import Task, TaskSpec, new_task_id, timestamp


class TaskStore:
    """任务目录结构：

    .zgent/tasks/<task_id>/
        task.json      # 状态机 + 计划 + 验收结果，随时可恢复
        trace.jsonl    # 追加式事件轨迹
        report.md      # 交付物
        sources.json   # 来源清单
    """

    def __init__(self, state_dir: Path) -> None:
        self.root = state_dir / "tasks"

    def create(self, spec: TaskSpec) -> Task:
        task = Task(id=new_task_id(), spec=spec)
        self.dir(task.id).mkdir(parents=True, exist_ok=True)
        self.save(task)
        return task

    def dir(self, task_id: str) -> Path:
        return self.root / task_id

    def save(self, task: Task) -> None:
        task.updated_at = timestamp()
        path = self.dir(task.id) / "task.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".json.tmp")
        temp.write_text(json.dumps(task.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(path)

    def load(self, task_id: str) -> Task:
        path = self.dir(task_id) / "task.json"
        if not path.exists():
            raise FileNotFoundError(f"任务不存在：{task_id}")
        return Task.from_dict(json.loads(path.read_text(encoding="utf-8")))

    def latest(self) -> Task | None:
        files = sorted(self.root.glob("*/task.json"), key=lambda p: p.stat().st_mtime)
        return Task.from_dict(json.loads(files[-1].read_text(encoding="utf-8"))) if files else None

    def summaries(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for path in sorted(self.root.glob("*/task.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            items.append(
                {
                    "id": data.get("id", path.parent.name),
                    "status": data.get("status", "unknown"),
                    "goal": (data.get("spec") or {}).get("goal", ""),
                    "updated_at": data.get("updated_at", 0),
                }
            )
        return items

    def trace(self, task: Task, event_type: str, data: dict[str, Any] | None = None) -> dict[str, Any]:
        event = {"ts": time.time(), "task": task.id, "type": event_type, "data": data or {}}
        self.dir(task.id).mkdir(parents=True, exist_ok=True)
        with (self.dir(task.id) / "trace.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(event, ensure_ascii=False) + "\n")
        return event

    def artifact(self, task: Task, name: str, content: str) -> str:
        path = self.dir(task.id) / name
        path.write_text(content, encoding="utf-8")
        relative = f"{task.id}/{name}"
        if relative not in task.artifacts:
            task.artifacts.append(relative)
        return relative
