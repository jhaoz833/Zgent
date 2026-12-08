from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..types import Message


@dataclass
class Session:
    """一次对话。JSONL 追加写入，一行一条消息，方便 grep 和后续迁移到 DB。"""

    id: str
    path: Path
    messages: list[Message] = field(default_factory=list)

    @classmethod
    def new(cls, sessions_dir: Path) -> "Session":
        sessions_dir.mkdir(parents=True, exist_ok=True)
        session_id = f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:4]}"
        return cls(id=session_id, path=sessions_dir / f"{session_id}.jsonl")

    @classmethod
    def load(cls, path: Path) -> "Session":
        session = cls(id=path.stem, path=path)
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                session.messages.append(Message.from_dict(json.loads(line)))
            except (json.JSONDecodeError, TypeError, ValueError, KeyError):
                # 单行写坏（断电、磁盘满）不应该让整个会话打不开。
                continue
        return session

    @classmethod
    def latest(cls, sessions_dir: Path) -> "Session | None":
        files = sorted(sessions_dir.glob("*.jsonl"), key=lambda p: p.stat().st_mtime)
        return cls.load(files[-1]) if files else None

    def append(self, message: Message) -> None:
        self.messages.append(message)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(message.to_dict(), ensure_ascii=False) + "\n")

    def rewrite(self, messages: list[Message]) -> None:
        """整份重写会话文件。截断与编辑重发都要丢掉后半段，只能重写。"""
        self.messages = list(messages)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".jsonl.tmp")
        with temporary.open("w", encoding="utf-8") as fh:
            for message in self.messages:
                fh.write(json.dumps(message.to_dict(), ensure_ascii=False) + "\n")
        temporary.replace(self.path)

    def truncate(self, keep: int) -> int:
        """只保留前 keep 条消息，返回实际保留条数。"""
        count = max(0, min(int(keep), len(self.messages)))
        self.rewrite(self.messages[:count])
        return count

    def fork(self, keep: int) -> "Session":
        """从当前会话的前 keep 条消息分叉出一个新会话。"""
        count = max(0, min(int(keep), len(self.messages)))
        clone = Session.new(self.path.parent)
        clone.rewrite(self.messages[:count])
        return clone

    @property
    def title_path(self) -> Path:
        return self.path.with_suffix(".title")

    def title(self) -> str:
        """自定义标题优先，否则取第一条用户消息。"""
        if self.title_path.exists():
            try:
                custom = self.title_path.read_text(encoding="utf-8").strip()
                if custom:
                    return custom
            except OSError:
                pass
        for message in self.messages:
            if message.role == "user":
                return " ".join(message.content.split())[:60] or "(空会话)"
        return "(空会话)"

    def set_title(self, title: str) -> None:
        clean = " ".join(str(title).split())[:60]
        if not clean:
            self.title_path.unlink(missing_ok=True)
            return
        self.title_path.write_text(clean, encoding="utf-8")


def list_sessions(sessions_dir: Path, limit: int | None = None) -> list[dict[str, Any]]:
    """按最近更新排序的会话摘要，供 Web 侧历史列表使用。

    limit 只读取最近更新的若干会话文件，避免列全部工作区时反复解析磁盘。
    """
    if not sessions_dir.exists():
        return []
    paths: list[tuple[float, Path]] = []
    for path in sessions_dir.glob("*.jsonl"):
        try:
            paths.append((path.stat().st_mtime, path))
        except OSError:
            continue
    paths.sort(key=lambda item: item[0], reverse=True)
    if limit is not None and limit > 0:
        paths = paths[:limit]
    items: list[dict[str, Any]] = []
    for updated_at, path in paths:
        try:
            session = Session.load(path)
        except (OSError, ValueError, json.JSONDecodeError):
            continue
        if not session.messages:
            continue
        preview = ""
        for message in reversed(session.messages):
            if message.role in {"user", "assistant"} and message.content.strip():
                preview = " ".join(message.content.split())[:120]
                break
        count = sum(
            1 for message in session.messages
            if message.role in {"user", "assistant"} and message.content.strip()
        )
        items.append({
            "id": session.id,
            "title": session.title(),
            "preview": preview,
            "updated_at": updated_at,
            "message_count": count,
        })
    return items
