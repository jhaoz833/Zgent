"""项目注册表：桌面端左侧「项目」列表的数据来源。

一个项目 = 一个工作区目录。每个项目在各自的 ``<项目>/.zgent/`` 下拥有独立的
会话、记忆与配置；注册表本身放在应用级目录，不随项目切换而移动。

注册表是纯 JSON，落盘即可，没有数据库。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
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
        # 先写临时文件再原子替换：进程中断时不会留下半截注册表。
        temp = self.path.with_name(self.path.name + ".tmp")
        temp.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        os.replace(temp, self.path)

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

    def create(self, parent: Path, name: str) -> Project:
        """在 parent 下创建名为 name 的目录，并登记为项目。"""
        if not str(name or "").strip():
            raise ValueError("项目名称不能为空")
        parent = Path(parent).expanduser().resolve()
        if not parent.is_dir():
            raise NotADirectoryError(f"父目录不存在或不是目录：{parent}")
        clean = sanitize_name(name)
        target = (parent / clean).resolve()
        if target.parent != parent:
            raise ValueError("项目名称不能包含路径分隔符")
        if target.exists():
            if not target.is_dir():
                raise ValueError(f"目标路径已被文件占用：{target}")
            if any(target.iterdir()):
                raise ValueError(f"目录已存在且非空：{target}")
        target.mkdir(parents=True, exist_ok=True)
        (target / ".zgent").mkdir(exist_ok=True)
        return self.add(target, clean)

    def rename(self, project_id: str, name: str) -> Project | None:
        """只改显示名，不改路径，不改 id。"""
        project = self.get(project_id)
        if project is None:
            return None
        project.name = sanitize_name(name, project.name)
        return project

    def relocate(self, project_id: str, new_path: Path, migrate: bool = True) -> Project:
        """把项目路径改到 new_path；id 随路径重新计算；可选复制旧 .zgent。"""
        project = self.get(project_id)
        if project is None:
            raise KeyError(f"项目不存在：{project_id}")
        new_path = Path(new_path).expanduser().resolve()
        if not new_path.is_dir():
            raise NotADirectoryError(f"新路径不存在或不是目录：{new_path}")
        new_id = project_id_for(new_path)
        if new_id != project_id and self.get(new_id) is not None:
            raise ValueError("目标目录已经被其他项目占用")
        old_id = project.id
        if migrate:
            old_state = Path(project.path) / ".zgent"
            new_state = new_path / ".zgent"
            if old_state.is_dir() and not new_state.exists():
                shutil.copytree(old_state, new_state)
        project.path = str(new_path)
        project.id = new_id
        if self.active_id == old_id:
            self.active_id = new_id
        return project

    def purge_state(self, project_id: str) -> bool:
        """只删除 <项目>/.zgent，不删除项目其他文件，也不改注册表。"""
        project = self.get(project_id)
        if project is None:
            return False
        state = Path(project.path) / ".zgent"
        if state.name != ".zgent":
            return False
        if state.exists():
            shutil.rmtree(state)
        return True


_SAFE_NAME = re.compile(r'[\\/:*?"<>|\r\n\t]+')


def sanitize_name(name: str, fallback: str = "未命名项目") -> str:
    """清掉文件系统不允许出现在名字里的字符。"""
    clean = _SAFE_NAME.sub("", str(name or "")).strip()
    return (clean or fallback)[:40]
