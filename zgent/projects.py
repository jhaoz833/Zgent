"""项目注册表：桌面端左侧「项目」列表的数据来源。

一个项目 = 一个工作区目录。每个项目在各自的 ``<项目>/.zgent/`` 下拥有独立的
会话、记忆、配置和 Agent 沙箱；注册表本身放在应用级目录，不随项目切换而移动。

注册表是纯 JSON，落盘即可，没有数据库。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REGISTRY_NAME = "projects.json"
REGISTRY_VERSION = 1


def project_id_for(path: Path) -> str:
    """由路径推出稳定 id：同一个目录永远得到同一个 id。"""
    raw = os.path.normcase(str(path.resolve()))
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def default_name(path: Path) -> str:
    """给项目起个像样的名字：目录名，同名时补上父目录。"""
    name = path.name or str(path)
    if not name:
        return "项目"
    return name[:40]


@dataclass
class Project:
    id: str
    name: str
    path: str
    added_at: str = ""
    last_opened_at: str = ""
    missing: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "path": self.path,
            "added_at": self.added_at,
            "last_opened_at": self.last_opened_at,
            "missing": self.missing,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Project":
        return cls(
            id=str(data.get("id") or ""),
            name=str(data.get("name") or ""),
            path=str(data.get("path") or ""),
            added_at=str(data.get("added_at") or ""),
            last_opened_at=str(data.get("last_opened_at") or ""),
            missing=bool(data.get("missing")),
        )


@dataclass
class ProjectRegistry:
    """项目清单：读、改、存。"""

    path: Path
    projects: list[Project] = field(default_factory=list)
    active_id: str = ""

    @classmethod
    def load(cls, app_dir: Path) -> "ProjectRegistry":
        registry = cls(path=Path(app_dir) / REGISTRY_NAME)
        try:
            raw = registry.path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return registry
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return registry
        if not isinstance(data, dict):
            return registry
        rows = data.get("projects")
        if isinstance(rows, list):
            registry.projects = [
                Project.from_dict(row) for row in rows if isinstance(row, dict)
            ]
        registry.active_id = str(data.get("active") or "")
        return registry

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": REGISTRY_VERSION,
            "active": self.active_id,
            "projects": [project.to_dict() for project in self.projects],
        }
        self.path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    # ------------------------------------------------------------------ 查询

    def list(self) -> list[Project]:
        """列出项目，并把已经不存在的目录标成 missing。"""
        for project in self.projects:
            project.missing = not Path(project.path).is_dir()
        return self.projects

    def get(self, project_id: str) -> Project | None:
        for project in self.projects:
            if project.id == project_id:
                return project
        return None

    def by_path(self, path: Path) -> Project | None:
        target = project_id_for(path)
        return self.get(target)

    @property
    def active(self) -> Project | None:
        if self.active_id:
            found = self.get(self.active_id)
            if found is not None:
                return found
        return self.projects[0] if self.projects else None

    # ------------------------------------------------------------------ 修改

    def add(self, path: Path, name: str = "") -> Project:
        """登记一个项目；已存在就直接返回。"""
        resolved = Path(path).expanduser().resolve()
        project_id = project_id_for(resolved)
        existing = self.get(project_id)
        if existing is not None:
            if name and existing.name != name:
                existing.name = name
            return existing
        project = Project(
            id=project_id,
            name=(name or default_name(resolved))[:40],
            path=str(resolved),
            added_at=time.strftime("%Y-%m-%dT%H:%M:%S"),
            last_opened_at=time.strftime("%Y-%m-%dT%H:%M:%S"),
        )
        self.projects.append(project)
        return project

    def remove(self, project_id: str) -> bool:
        before = len(self.projects)
        self.projects = [project for project in self.projects if project.id != project_id]
        removed = len(self.projects) != before
        if removed and self.active_id == project_id:
            self.active_id = self.projects[0].id if self.projects else ""
        return removed

    def set_active(self, project_id: str) -> bool:
        if self.get(project_id) is None:
            return False
        self.active_id = project_id
        for project in self.projects:
            if project.id == project_id:
                project.last_opened_at = time.strftime("%Y-%m-%dT%H:%M:%S")
        return True


_SAFE_NAME = re.compile(r'[\\/:*?"<>|\r\n\t]+')


def sanitize_name(name: str, fallback: str = "未命名项目") -> str:
    """清掉文件系统不允许出现在名字里的字符。"""
    clean = _SAFE_NAME.sub("", str(name or "")).strip()
    return (clean or fallback)[:40]
