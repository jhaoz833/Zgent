from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import sys
import threading
import time
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx

from .config import PROVIDER_PRESETS, Config, default_app_dir, mask_secret
from .context import ContextBudget
from .events import Event
from .loop import Agent, build_system_prompt
from .memory.evidence import EvidenceStore
from .memory.session import Session, list_sessions
from .modes import (
    DEFAULT_EFFORT,
    DEFAULT_PERMISSION,
    DEFAULT_RUN_MODE,
    EFFORT_LABELS,
    EFFORT_LEVELS,
    PERMISSION_HINTS,
    PERMISSION_LABELS,
    PERMISSION_MODES,
    RUN_MODE_HINTS,
    RUN_MODE_LABELS,
    RUN_MODES,
    normalize_effort,
    normalize_permission,
    normalize_run_mode,
)
from .projects import Project, ProjectRegistry, sanitize_name
from .providers import MockProvider, OpenAICompatProvider
from .skills import load_skills
from .tools.builtin import build_tools
from .tools.gateway import ToolGateway
from .tools.todo import TodoList
from .workspace import EXCLUDED_DIRS, Workspace

def _resource_dir() -> Path:
    """PyInstaller 单文件模式会把资源解压到 _MEIPASS，源码运行时用包内目录。"""
    bundled = getattr(sys, "_MEIPASS", None)
    if bundled:
        return Path(bundled) / "zgent" / "web"
    return Path(__file__).parent / "web"


WEB_DIR = _resource_dir()
INDEX_FILE = WEB_DIR / "index.html"
THEME_CSS = WEB_DIR / "theme.css"
APP_CSS = WEB_DIR / "app.css"
WORKBENCH_CSS = WEB_DIR / "workbench.css"
APP_NAV_CSS = WEB_DIR / "app-nav.css"
SETTINGS_FILE = WEB_DIR / "settings.html"
SETTINGS_CSS = WEB_DIR / "settings.css"
SETTINGS_JS = WEB_DIR / "settings.js"
MANIFEST_FILE = WEB_DIR / "manifest.webmanifest"
SERVICE_WORKER = WEB_DIR / "sw.js"
ICON_SVG = WEB_DIR / "icon.svg"
ICON_192 = WEB_DIR / "icon-192.png"
ICON_512 = WEB_DIR / "icon-512.png"

APPROVAL_TIMEOUT = 180.0
MAX_TREE_ENTRIES = 800
MAX_PREVIEW_BYTES = 256 * 1024



def make_provider(config: Config):
    if config.provider in {"mock", "offline"}:
        return MockProvider()
    return OpenAICompatProvider(
        config.base_url,
        config.api_key,
        config.model,
        config.temperature,
        timeout=config.timeout,
        max_tokens=config.max_tokens,
        include_usage=config.include_usage,
        send_reasoning_effort=config.send_reasoning_effort,
    )


class AppState:
    """一个项目的运行时状态：会话、记忆、配置、能力包、Agent 沙箱。"""

    def __init__(self, config: Config, project: Project | None = None) -> None:
        self.config = config
        self.project = project
        self.skills = load_skills(config.skills_dir)
        self.memory = EvidenceStore(config.state_dir / "memory")
        self.provider = make_provider(config)
        self.sessions: dict[str, Session] = {}
        self.todos: dict[str, TodoList] = {}
        self.approvals: dict[str, tuple[asyncio.AbstractEventLoop, asyncio.Future]] = {}
        self.running: dict[str, dict[str, Any]] = {}
        self.usage: dict[str, dict[str, Any]] = {}
        self.lock = threading.Lock()
        self.agent_root = config.state_dir / "workspace"
        self.agent_root.mkdir(parents=True, exist_ok=True)
        self.agent_workspace = Workspace(self.agent_root)

    @property
    def project_id(self) -> str:
        return self.project.id if self.project else ""

    @property
    def project_name(self) -> str:
        return self.project.name if self.project else ""

    @property
    def project_path(self) -> str:
        return str(self.config.workspace)

    @property
    def work_root(self) -> Path:
        """Agent 实际工作的根目录：开了「在项目里工作」就是项目根，否则是沙箱。"""
        if self.config.work_in_project:
            project = Path(self.config.workspace)
            if project.is_dir():
                return project
        return self.agent_root

    @property
    def work_workspace(self) -> Workspace:
        """文件面板用的工作区视图，指向 work_root。"""
        return Workspace(self.work_root)

    def record_usage(self, session_id: str, payload: dict[str, Any]) -> None:
        """累计每个会话的 token 用量，工作台用来显示这一轮花了多少。"""
        with self.lock:
            current = self.usage.setdefault(
                session_id,
                {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "turns": 0},
            )
            current["prompt_tokens"] = int(payload.get("prompt_tokens", 0))
            current["completion_tokens"] = int(payload.get("completion_tokens", 0))
            current["total_tokens"] = int(payload.get("total_tokens", 0))
            current["estimated"] = bool(payload.get("estimated"))
            current["turns"] = current.get("turns", 0) + 1

    def reconfigure(self, config: Config) -> None:
        """运行时换模型：会话与工具保留，只替换 provider 和参数。"""
        with self.lock:
            self.config = config
            self.provider = make_provider(config)

    def todos_for(self, session_id: str) -> TodoList:
        with self.lock:
            todos = self.todos.get(session_id)
            if todos is None:
                todos = TodoList()
                self.todos[session_id] = todos
            return todos

    def tool_catalog(self) -> list[dict[str, Any]]:
        """工具清单只读，构造一次即可复用。"""
        if not hasattr(self, "_tool_catalog"):
            registry = build_tools(self.agent_root, TodoList())
            self._tool_catalog = ToolGateway(registry).describe()
        return self._tool_catalog

    def settings_payload(self) -> dict[str, Any]:
        config = self.config
        return {
            "provider": config.provider,
            "base_url": config.base_url,
            "model": config.model,
            "api_key_set": bool(config.api_key),
            "api_key_hint": mask_secret(config.api_key),
            "temperature": config.temperature,
            "max_steps": config.max_steps,
            "max_tokens": config.max_tokens,
            "timeout": config.timeout,
            "context_tokens": config.context_tokens,
            "include_usage": config.include_usage,
            "send_reasoning_effort": config.send_reasoning_effort,
            "work_in_project": config.work_in_project,
            "work_root": str(self.work_root),
            "workspace": str(config.workspace),
            "source": config.settings_source,
            "backup_available": config.settings_path.with_suffix(".json.bak").exists(),
            "presets": PROVIDER_PRESETS,
        }


    def session(self, session_id: str | None) -> Session:
        key = session_id or "main"
        with self.lock:
            session = self.sessions.get(key)
            if session is None:
                session = Session.new(self.config.sessions_dir)
                self.sessions[key] = session
            return session

    def create_session(self) -> Session:
        session = Session.new(self.config.sessions_dir)
        with self.lock:
            self.sessions[session.id] = session
        return session

    @staticmethod
    def valid_session_id(session_id: str) -> bool:
        """会话 ID 直接拼文件名，先挡掉路径穿越。"""
        return bool(session_id) and Path(session_id).name == session_id and not session_id.endswith(".jsonl")

    def load_session(self, session_id: str) -> Session | None:
        if not self.valid_session_id(session_id):
            return None
        path = self.config.sessions_dir / f"{session_id}.jsonl"
        if not path.exists():
            return None
        try:
            session = Session.load(path)
        except (OSError, ValueError, json.JSONDecodeError):
            return None
        with self.lock:
            self.sessions[session.id] = session
        return session

    def rename_session(self, session_id: str, title: str) -> bool:
        session = self.load_session(session_id)
        if session is None:
            return False
        session.set_title(title)
        return True

    def delete_session(self, session_id: str) -> bool:
        if not self.valid_session_id(session_id):
            return False
        path = self.config.sessions_dir / f"{session_id}.jsonl"
        if not path.exists():
            return False
        try:
            path.unlink()
            path.with_suffix(".title").unlink(missing_ok=True)
        except OSError:
            return False
        with self.lock:
            self.sessions.pop(session_id, None)
        return True

    @property
    def model_label(self) -> str:
        if self.config.provider in {"mock", "offline"}:
            return "mock（离线）"
        return self.config.model


def _session_markdown(session: Session) -> str:
    """把会话导出成可直接分享的 Markdown。"""
    lines = [
        f"# {session.title()}",
        "",
        f"- 会话：`{session.id}`",
        f"- 消息数：{len(session.messages)}",
        "",
    ]
    for message in session.messages:
        text = (message.content or "").strip()
        if not text:
            continue
        if message.role == "user":
            lines += ["## 用户", "", text, ""]
        elif message.role == "assistant":
            lines += ["## Zgent", "", text, ""]
    return "\n".join(lines).rstrip() + "\n"


def _tree_entries(root: Path, limit: int = MAX_TREE_ENTRIES) -> list[dict[str, Any]]:
    """把工作区拍平成前端可直接渲染的条目列表（目录在前，同级按名称）。"""
    entries: list[dict[str, Any]] = []
    for base, dirs, names in os.walk(root):
        dirs[:] = sorted(name for name in dirs if name not in EXCLUDED_DIRS)
        relative_base = Path(base).relative_to(root)
        for name in dirs:
            entries.append({
                "path": (relative_base / name).as_posix(),
                "type": "dir",
                "size": 0,
            })
        for name in sorted(names):
            if name.endswith(".pyc"):
                continue
            path = Path(base) / name
            try:
                size = path.stat().st_size
            except OSError:
                continue
            entries.append({
                "path": (relative_base / name).as_posix(),
                "type": "file",
                "size": size,
            })
        if len(entries) >= limit:
            break
    entries.sort(key=lambda item: (item["type"] != "dir", item["path"].lower()))
    return entries[:limit]


class ProjectManager:
    """按项目切换运行时状态。

    每个项目一套独立的 AppState：会话、配置、记忆、Agent 沙箱都不串。
    项目注册表放在应用级目录，不随项目切换而移动。
    """

    def __init__(self, base: Config) -> None:
        self.base = base
        self.registry = ProjectRegistry.load(base.app_state_dir)
        self._states: dict[str, AppState] = {}
        if not self.registry.projects:
            self.registry.add(base.workspace)
            self.registry.set_active(self.registry.projects[0].id)
            self.registry.save()

    # ------------------------------------------------------------------ 取状态

    def state(self, project_id: str | None = None) -> AppState:
        """拿到指定项目（缺省为当前项目）的运行时状态。"""
        target = project_id or self.registry.active_id
        if target and target in self._states:
            return self._states[target]
        project = self.registry.get(target) if target else None
        if project is None:
            project = self.registry.active
        if project is None:
            # 注册表空了：退回启动目录，保证服务还能用。
            project = self.registry.add(self.base.workspace)
            self.registry.set_active(project.id)
            self.registry.save()
        config = self.base.for_project(Path(project.path))
        state = AppState(config, project=project)
        self._states[project.id] = state
        return state

    # ------------------------------------------------------------------ 项目表

    def list(self) -> list[dict[str, Any]]:
        rows = []
        for project in self.registry.list():
            rows.append({**project.to_dict(), "active": project.id == self.registry.active_id})
        return rows

    def payload(self) -> dict[str, Any]:
        return {
            "projects": self.list(),
            "active": self.registry.active_id,
        }

    def add(self, path: Path, name: str = "") -> dict[str, Any]:
        """登记新项目：复制当前项目的配置过去，免得每次都要重填密钥。"""
        current = self.state()
        project = self.registry.add(path, name)
        if project.id not in self._states:
            target_settings = Path(project.path) / ".zgent" / "settings.json"
            source_settings = current.config.settings_path
            if not target_settings.exists() and source_settings.exists():
                try:
                    target_settings.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source_settings, target_settings)
                except OSError:
                    pass
        self.registry.save()
        return project.to_dict()

    def remove(self, project_id: str) -> bool:
        removed = self.registry.remove(project_id)
        if removed:
            self._states.pop(project_id, None)
            self.registry.save()
        return removed

    def activate(self, project_id: str) -> AppState:
        if not self.registry.set_active(project_id):
            return self.state()
        self.registry.save()
        return self.state(project_id)


class ZgentServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int], config: Config) -> None:
        super().__init__(address, Handler)
        self.projects = ProjectManager(config)

    @property
    def state(self) -> AppState:
        """当前项目的运行时状态（兼容旧代码里 server.state 的写法）。"""
        return self.projects.state()

    def bootstrap(self, session_id: str | None = None, project_id: str | None = None) -> dict[str, Any]:
        state = self.projects.state(project_id)
        # 优先恢复页面记住的会话；其次接着上次聊过的会话，避免刷新就丢上下文。
        session = state.load_session(session_id) if session_id else None
        if session is None:
            with state.lock:
                session = state.sessions.get("main")
            if session is None:
                latest = Session.latest(state.config.sessions_dir)
                session = state.load_session(latest.id) if latest else None
            if session is None:
                session = state.session(None)
        # 统一按 session.id 可寻址：首次启动走 "main" 时也能被后续 /api/chat 接上。
        with state.lock:
            state.sessions[session.id] = session
        history = [
            {"role": message.role, "content": message.content}
            for message in session.messages
            if message.role in {"user", "assistant"} and message.content.strip()
        ]
        todos = state.todos_for(session.id)
        return {
            "model": state.model_label,
            "workspace": str(state.config.workspace),
            "agent_root": str(state.agent_root),
            "work_root": str(state.work_root),
            "work_in_project": bool(state.config.work_in_project),
            "project": state.project.to_dict() if state.project else {},
            "projects": self.projects.payload(),
            "session": session.id,
            "running": session.id in state.running,
            "messages": history,
            "todos": todos.to_dict() if todos.items else None,
            "tools": state.tool_catalog(),
            "usage": state.usage.get(session.id),
            "context_tokens": state.config.context_tokens,
            "provider": state.config.provider,
            "skills": [
                {"name": skill.name, "description": skill.description}
                for skill in state.skills.values()
            ],
        }


class Handler(BaseHTTPRequestHandler):
    server: ZgentServer

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send_json(self, data: dict[str, Any], status: int = 200) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path: Path) -> None:
        if not path.exists():
            self._send_json({"error": "not found"}, 404)
            return
        body = path.read_bytes()
        content_type = {
            ".html": "text/html; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".js": "application/javascript; charset=utf-8",
            ".svg": "image/svg+xml",
            ".png": "image/png",
            ".webmanifest": "application/manifest+json",
        }.get(path.suffix, "application/octet-stream")
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        route, _, query = self.path.partition("?")
        params = parse_qs(query)
        project_id = (params.get("project") or [None])[0]
        state = self.server.projects.state(project_id)
        if route in {"/", "/index.html"}:
            self._send_file(INDEX_FILE)
        elif route == "/theme.css":
            self._send_file(THEME_CSS)
        elif route == "/app.css":
            self._send_file(APP_CSS)
        elif route == "/app-nav.css":
            self._send_file(APP_NAV_CSS)
        elif route == "/workbench.css":
            self._send_file(WORKBENCH_CSS)
        elif route in {"/settings", "/settings/"}:
            self._send_file(SETTINGS_FILE)
        elif route == "/settings.css":
            self._send_file(SETTINGS_CSS)
        elif route == "/settings.js":
            self._send_file(SETTINGS_JS)
        elif route == "/manifest.webmanifest":
            self._send_file(MANIFEST_FILE)
        elif route == "/sw.js":
            self._send_file(SERVICE_WORKER)
        elif route == "/icon.svg":
            self._send_file(ICON_SVG)
        elif route == "/icon-192.png":
            self._send_file(ICON_192)
        elif route == "/icon-512.png":
            self._send_file(ICON_512)
        elif route == "/api/settings":
            self._send_json(state.settings_payload())
        elif route == "/api/projects":
            self._send_json(self.server.projects.payload())
        elif route == "/api/modes":
            self._send_json({
                "efforts": [
                    {"value": value, "label": EFFORT_LABELS.get(value, value)}
                    for value in EFFORT_LEVELS
                ],
                "permissions": [
                    {"value": value, "label": PERMISSION_LABELS.get(value, value), "hint": PERMISSION_HINTS.get(value, "")}
                    for value in PERMISSION_MODES
                ],
                "run_modes": [
                    {"value": value, "label": RUN_MODE_LABELS.get(value, value), "hint": RUN_MODE_HINTS.get(value, "")}
                    for value in RUN_MODES
                ],
                "defaults": {
                    "effort": DEFAULT_EFFORT,
                    "permission": DEFAULT_PERMISSION,
                    "run_mode": DEFAULT_RUN_MODE,
                },
            })
        elif route == "/api/bootstrap":
            requested = (params.get("session") or [None])[0]
            self._send_json(self.server.bootstrap(requested, project_id))
        elif route == "/api/tools":
            self._send_json({"tools": state.tool_catalog()})
        elif route == "/api/sessions":
            self._send_json({"sessions": list_sessions(state.config.sessions_dir)})
        elif route.startswith("/api/sessions/") and route.endswith("/export"):
            session_id = route[len("/api/sessions/") : -len("/export")]
            session = state.load_session(session_id)
            if session is None:
                self._send_json({"error": "会话不存在"}, 404)
                return
            body = _session_markdown(session).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/markdown; charset=utf-8")
            self.send_header("Content-Disposition", f'attachment; filename="{session.id}.md"')
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif route.startswith("/api/sessions/"):
            session_id = route.removeprefix("/api/sessions/")
            session = state.load_session(session_id)
            if session is None:
                self._send_json({"error": "会话不存在"}, 404)
            else:
                todos = state.todos_for(session.id)
                self._send_json({
                    "session": session.id,
                    "todos": todos.to_dict() if todos.items else None,
                    "messages": [
                        {"role": message.role, "content": message.content}
                        for message in session.messages
                        if message.role in {"user", "assistant"} and message.content.strip()
                    ],
                })
        elif route == "/api/files":
            self._send_json({
                "root": str(state.work_root),
                "entries": _tree_entries(state.work_root),
            })
        elif route == "/api/file":
            relative = (params.get("path") or [""])[0]
            self._read_workspace_file(relative, state)
        else:
            self._send_json({"error": "not found"}, 404)

    def _read_workspace_file(self, relative: str, state: AppState | None = None) -> None:
        state = state or self.server.state
        if not relative:
            self._send_json({"error": "缺少 path 参数"}, 400)
            return
        try:
            target = state.work_workspace.resolve(relative)
        except PermissionError as exc:
            self._send_json({"error": str(exc)}, 403)
            return
        if not target.is_file():
            self._send_json({"error": "文件不存在"}, 404)
            return
        try:
            raw = target.read_bytes()[:MAX_PREVIEW_BYTES]
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            self._send_json({"error": "二进制文件，不支持预览"}, 415)
            return
        except OSError as exc:
            self._send_json({"error": f"读取失败：{exc}"}, 500)
            return
        self._send_json({
            "path": relative,
            "size": target.stat().st_size,
            "truncated": target.stat().st_size > MAX_PREVIEW_BYTES,
            "content": text,
        })


    def do_POST(self) -> None:
        route = self.path.split("?", 1)[0]
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw or b"{}")
        except json.JSONDecodeError:
            self._send_json({"error": "bad json"}, 400)
            return
        if not isinstance(payload, dict):
            self._send_json({"error": "bad payload"}, 400)
            return

        project_id = str(payload.get("project") or "") or None
        state = self.server.projects.state(project_id)

        if route == "/api/session":
            session = state.create_session()
            self._send_json({"session": session.id})
        elif route == "/api/projects":
            self._add_project(payload)
        elif route == "/api/projects/activate":
            self._activate_project(payload)
        elif (match := re.fullmatch(r"/api/projects/([0-9a-f]{6,32})", route)):
            if not self.server.projects.remove(match.group(1)):
                self._send_json({"error": "项目不存在"}, 404)
            else:
                self._send_json({"removed": match.group(1), **self.server.projects.payload()})
        elif (match := re.fullmatch(r"/api/sessions/([^/]+)/(title|delete)", route)):
            session_id, action = match.group(1), match.group(2)
            if action == "title":
                title = str(payload.get("title") or "").strip()
                if not state.rename_session(session_id, title):
                    self._send_json({"error": "会话不存在"}, 404)
                else:
                    self._send_json({"session": session_id, "title": " ".join(title.split())[:60]})
            elif not state.delete_session(session_id):
                self._send_json({"error": "会话不存在"}, 404)
            else:
                state.todos.pop(session_id, None)
                self._send_json({"deleted": session_id})
        elif (match := re.fullmatch(r"/api/approvals/([0-9a-f]{6,32})", route)):
            self._resolve_approval(match.group(1), bool(payload.get("approved")), state)
        elif route == "/api/chat":
            self._chat(payload)
        elif route == "/api/cancel":
            self._cancel_run(payload)
        elif route == "/api/settings":
            self._save_settings(payload)
        elif route == "/api/settings/test":
            self._test_settings(payload, state)
        elif route == "/api/settings/reset":
            self._reset_settings(state)
        elif route == "/api/settings/restore":
            self._restore_settings(state)
        else:
            self._send_json({"error": "not found"}, 404)

    def do_DELETE(self) -> None:
        """只支持一件事：把项目从注册表里摘掉（不删用户目录里的任何文件）。"""
        route = self.path.split("?", 1)[0]
        match = re.fullmatch(r"/api/projects/([0-9a-f]{6,32})", route)
        if not match:
            self._send_json({"error": "not found"}, 404)
            return
        if not self.server.projects.remove(match.group(1)):
            self._send_json({"error": "项目不存在"}, 404)
            return
        self._send_json({"removed": match.group(1), **self.server.projects.payload()})

    def _add_project(self, payload: dict[str, Any]) -> None:
        """登记一个新项目。"""
        raw_path = str(payload.get("path") or "").strip()
        if not raw_path:
            self._send_json({"error": "缺少项目路径"}, 400)
            return
        target = Path(raw_path).expanduser()
        if not target.is_dir():
            self._send_json({"error": f"目录不存在：{target}"}, 400)
            return
        name = sanitize_name(str(payload.get("name") or ""), target.name or "项目")
        project = self.server.projects.add(target, name)
        self._send_json({"project": project, **self.server.projects.payload()})

    def _activate_project(self, payload: dict[str, Any]) -> None:
        """切换当前项目：会话、配置、记忆、沙箱整套跟着换。"""
        project_id = str(payload.get("id") or "").strip()
        if not project_id:
            self._send_json({"error": "缺少项目 id"}, 400)
            return
        state = self.server.projects.activate(project_id)
        self._send_json({
            "project": state.project.to_dict() if state.project else {},
            **self.server.projects.payload(),
        })

    def _resolve_approval(self, approval_id: str, approved: bool, state: AppState) -> None:
        """把用户的批准结论送回正在等待的 Agent 协程（跨线程唤醒）。

        审批挂在发起它的那个项目上，所以必须按项目找，不能只看"当前项目"。
        """
        entry = state.approvals.get(approval_id)
        if entry is None:
            self._send_json({"error": "审批已失效"}, 404)
            return
        loop, future = entry

        def resolve() -> None:
            if not future.done():
                future.set_result(approved)

        loop.call_soon_threadsafe(resolve)
        self._send_json({"id": approval_id, "approved": approved})


    def _cancel_run(self, payload: dict[str, Any]) -> None:
        """跨线程取消正在运行的任务：从另一个标签页或刷新后的页面都能停。"""
        state = self.server.projects.state(str(payload.get("project") or "") or None)
        session_id = str(payload.get("session") or "")
        entry = state.running.get(session_id)
        if not entry or entry.get("task") is None:
            self._send_json({"cancelled": False, "reason": "没有正在运行的任务"}, 404)
            return
        entry["loop"].call_soon_threadsafe(entry["task"].cancel)
        self._send_json({"cancelled": True, "session": session_id})

    def _save_settings(self, payload: dict[str, Any]) -> None:
        state = self.server.projects.state(str(payload.get("project") or "") or None)
        current = state.config
        provider = str(payload.get("provider") or current.provider)
        if provider not in {"openai", "mock", "offline"}:
            self._send_json({"error": "未知的 provider"}, 400)
            return

        def number(key: str, default: Any, low: float, high: float, nullable: bool = False) -> Any:
            raw = payload.get(key, default)
            if raw is None or raw == "":
                return None if nullable else default
            try:
                value = float(raw) if key in {"temperature", "timeout"} else int(raw)
            except (TypeError, ValueError):
                raise ValueError(f"{key} 不是有效数字")
            if value < low or value > high:
                raise ValueError(f"{key} 超出范围（{low}–{high}）")
            return value

        try:
            temperature = number("temperature", current.temperature, 0, 2)
            max_steps = number("max_steps", current.max_steps, 1, 100)
            max_tokens = number("max_tokens", current.max_tokens, 1, 200000, nullable=True)
            timeout = number("timeout", current.timeout, 1, 3600)
            context_tokens = number("context_tokens", current.context_tokens, 512, 1000000)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, 400)
            return

        include_usage = payload.get("include_usage")
        if isinstance(include_usage, str):
            include_usage = include_usage.strip().lower() in {"1", "true", "yes", "on"}
        if not isinstance(include_usage, bool):
            include_usage = current.include_usage

        send_effort = payload.get("send_reasoning_effort")
        if isinstance(send_effort, str):
            send_effort = send_effort.strip().lower() in {"1", "true", "yes", "on"}
        if not isinstance(send_effort, bool):
            send_effort = current.send_reasoning_effort

        work_in_project = payload.get("work_in_project")
        if isinstance(work_in_project, str):
            work_in_project = work_in_project.strip().lower() in {"1", "true", "yes", "on"}
        if not isinstance(work_in_project, bool):
            work_in_project = current.work_in_project

        base_url = str(payload.get("base_url") or "").strip().rstrip("/") or current.base_url
        model = str(payload.get("model") or "").strip() or current.model
        if provider == "openai":
            if not base_url.startswith(("http://", "https://")):
                self._send_json({"error": "请填写以 http:// 或 https:// 开头的 Base URL"}, 400)
                return
            if not model:
                self._send_json({"error": "请填写模型名称"}, 400)
                return

        key_raw = payload.get("api_key")
        api_key = current.api_key if key_raw is None or str(key_raw) == "" else str(key_raw).strip()

        config = Config(
            model=model or current.model,
            base_url=base_url or current.base_url,
            api_key=api_key,
            provider=provider,
            temperature=temperature,
            max_steps=max_steps,
            max_tokens=max_tokens,
            timeout=timeout,
            context_tokens=context_tokens,
            include_usage=include_usage,
            send_reasoning_effort=send_effort,
            work_in_project=work_in_project,
            workspace=current.workspace,
            app_dir=current.app_dir,
        )
        # 保存前留一份上一版，避免误点预设后无法找回已调好的配置。
        try:
            previous = state.config.settings_path
            if previous.exists():
                previous.replace(previous.with_suffix(".json.bak"))
        except OSError:
            pass
        try:
            path = config.save_settings()
        except OSError as exc:
            self._send_json({"error": f"写入设置失败：{exc}"}, 500)
            return
        state.reconfigure(config)
        self._send_json({**state.settings_payload(), "saved": True, "path": str(path)})

    def _test_settings(self, payload: dict[str, Any], state: AppState) -> None:
        provider = str(payload.get("provider") or "openai")
        if provider in {"mock", "offline"}:
            self._send_json({
                "ok": True,
                "models": [],
                "count": 0,
                "latency_ms": 0,
                "message": "离线模式，无需连接模型服务",
            })
            return

        base_url = str(payload.get("base_url") or "").strip().rstrip("/")
        if not base_url.startswith(("http://", "https://")):
            self._send_json({"error": "请填写有效的 Base URL"}, 400)
            return
        key_raw = payload.get("api_key")
        api_key = str(key_raw).strip() if key_raw else state.config.api_key

        started = time.monotonic()
        try:
            with httpx.Client(timeout=httpx.Timeout(15.0, connect=8.0)) as client:
                response = client.get(
                    f"{base_url}/models",
                    headers={"Authorization": f"Bearer {api_key}"},
                )
        except httpx.HTTPError as exc:
            self._send_json({"ok": False, "error": f"连接失败：{exc}"}, 400)
            return
        latency = int((time.monotonic() - started) * 1000)

        if response.status_code >= 400:
            self._send_json({
                "ok": False,
                "latency_ms": latency,
                "error": f"HTTP {response.status_code}: {response.text[:260]}",
            }, 400)
            return
        try:
            data = response.json()
        except ValueError:
            self._send_json({"ok": False, "latency_ms": latency, "error": "服务返回的不是合法 JSON"}, 400)
            return

        models = [
            item.get("id") for item in (data.get("data") or [])
            if isinstance(item, dict) and item.get("id")
        ]
        self._send_json({
            "ok": True,
            "models": models[:40],
            "count": len(models),
            "latency_ms": latency,
            "message": f"连接成功，发现 {len(models)} 个模型",
        })

    def _reset_settings(self, state: AppState) -> None:
        path = state.config.settings_path
        if path.exists():
            try:
                path.unlink()
            except OSError as exc:
                self._send_json({"error": f"删除设置失败：{exc}"}, 500)
                return
        config = Config.from_env(state.config.workspace, state.config.app_dir)
        state.reconfigure(config)
        self._send_json({**state.settings_payload(), "reset": True})

    def _restore_settings(self, state: AppState) -> None:
        """把上一版 settings.json.bak 恢复回来。"""
        path = state.config.settings_path
        backup = path.with_suffix(".json.bak")
        if not backup.exists():
            self._send_json({"error": "没有找到上一版配置"}, 404)
            return
        try:
            data = json.loads(backup.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            self._send_json({"error": f"备份读取失败：{exc}"}, 500)
            return
        current = state.config
        # 先把当前配置存成新的备份，恢复后才能再次反向恢复。
        try:
            backup.write_text(
                json.dumps(current.to_settings(), ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        except OSError as exc:
            self._send_json({"error": f"备份当前配置失败：{exc}"}, 500)
            return
        for key in ("provider", "base_url", "model", "api_key", "temperature",
                    "max_steps", "max_tokens", "timeout", "context_tokens", "include_usage",
                    "send_reasoning_effort"):
            if key in data and data[key] is not None:
                setattr(current, key, data[key])
        try:
            current.save_settings()
        except OSError as exc:
            self._send_json({"error": f"写入设置失败：{exc}"}, 500)
            return
        state.reconfigure(current)
        self._send_json({**state.settings_payload(), "restored": True})

    def _chat(self, payload: dict[str, Any]) -> None:
        text = (payload.get("text") or "").strip()
        if not text:
            self._send_json({"error": "empty message"}, 400)
            return

        state = self.server.projects.state(str(payload.get("project") or "") or None)
        session = state.session(payload.get("session"))
        skill = state.skills.get(payload.get("skill") or "")
        with state.lock:
            busy = session.id in state.running
            if not busy:
                state.running[session.id] = {"loop": None, "task": None, "started_at": time.time()}
        if busy:
            self._send_json({"error": "该会话已有任务在运行，请先停止或等待完成"}, 409)
            return
        raw_acceptance = payload.get("acceptance")
        acceptance = (
            [str(item).strip()[:500] for item in raw_acceptance if str(item).strip()][:20]
            if isinstance(raw_acceptance, list)
            else []
        )
        try:
            max_repairs = max(0, min(5, int(payload.get("max_repairs", 1))))
        except (TypeError, ValueError):
            max_repairs = 1

        # 输入区的三个标准件：推理档位、权限模式、计划/执行。
        effort = normalize_effort(payload.get("effort"))
        permission = normalize_permission(payload.get("permission"))
        run_mode = normalize_run_mode(payload.get("run_mode"))

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()

        try:
            asyncio.run(
                self._pump(
                    session=session,
                    text=text,
                    skill=skill,
                    acceptance=acceptance,
                    verify=bool(payload.get("verify")),
                    max_repairs=max_repairs,
                    effort=effort,
                    permission=permission,
                    run_mode=run_mode,
                    state=state,
                )
            )
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            # _pump 未启动就失败时，清掉占位，避免会话被永久标记为运行中。
            with state.lock:
                entry = state.running.get(session.id)
                if entry is not None and entry.get("task") is None:
                    state.running.pop(session.id, None)

    async def _pump(
        self,
        session: Session,
        text: str,
        skill: Any,
        acceptance: list[str],
        verify: bool,
        max_repairs: int,
        effort: str = DEFAULT_EFFORT,
        permission: str = DEFAULT_PERMISSION,
        run_mode: str = DEFAULT_RUN_MODE,
        state: AppState | None = None,
    ) -> None:
        """事件流与审批共用一条队列：Agent 协程往队列里放事件，主协程负责写 SSE。"""
        state = state or self.server.state
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[Event | None] = asyncio.Queue()

        async def approver(name: str, args: dict[str, Any]) -> bool:
            approval_id = uuid.uuid4().hex[:12]
            future: asyncio.Future[bool] = loop.create_future()
            state.approvals[approval_id] = (loop, future)
            await queue.put(Event("approval_required", {
                "id": approval_id,
                "name": name,
                "arguments": json.dumps(args, ensure_ascii=False, default=str),
            }))
            try:
                approved = await asyncio.wait_for(future, timeout=APPROVAL_TIMEOUT)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                approved = False
            finally:
                state.approvals.pop(approval_id, None)
            await queue.put(Event("approval_resolved", {
                "id": approval_id,
                "name": name,
                "approved": approved,
            }))
            return approved

        todos = state.todos_for(session.id)
        registry = build_tools(
            state.agent_root,
            todos,
            project_dir=state.config.workspace,
            work_in_project=state.config.work_in_project,
        )
        provider = state.provider
        with_effort = getattr(provider, "with_effort", None)
        if callable(with_effort):
            provider = with_effort(effort)
        agent = Agent(
            provider=provider,
            tools=registry,
            session=session,
            system_prompt=build_system_prompt(skill, str(state.work_root)),
            max_steps=state.config.max_steps,
            skill_name=skill.name if skill else None,
            gateway=ToolGateway(registry, approver=approver, approval_mode=permission),
            memory=state.memory,
            skills=state.skills,
            auto_skill=skill is None,
            model_verification=verify,
            acceptance=acceptance,
            max_repairs=max_repairs,
            todos=todos,
            context_budget=ContextBudget(max_tokens=state.config.context_tokens),
            # 输入区的三个标准件直接进任务契约：档位缩放执行预算，
            # 权限决定要不要问人，计划模式决定能不能动手。
            effort=effort,
            permission=permission,
            run_mode=run_mode,
        )

        async def produce() -> None:
            try:
                async for event in agent.run(text):
                    if event.type == "usage":
                        state.record_usage(session.id, event.data)
                    await queue.put(event)
            except asyncio.CancelledError:
                queue.put_nowait(Event("run_cancelled", {"session": session.id}))
                raise
            except Exception as exc:  # 兜底：任何异常都要让前端看到，而不是静默断流
                await queue.put(Event("error", {"message": f"{type(exc).__name__}: {exc}"}))
            finally:
                queue.put_nowait(None)

        producer = asyncio.create_task(produce())
        with state.lock:
            entry = state.running.setdefault(session.id, {})
            entry.update({"loop": loop, "task": producer})
        try:
            while True:
                event = await queue.get()
                if event is None:
                    break
                line = f"data: {json.dumps(event.to_dict(), ensure_ascii=False)}\n\n"
                try:
                    self.wfile.write(line.encode("utf-8"))
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    break
        finally:
            if not producer.done():
                producer.cancel()
            for approval_id, (_loop, future) in list(state.approvals.items()):
                if not future.done():
                    future.cancel()
                state.approvals.pop(approval_id, None)
            with state.lock:
                state.running.pop(session.id, None)


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass

    # 默认以代码所在的包根目录为工作区：从任意目录启动都读写同一份配置。
    package_root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(prog="zgent-web", description="Zgent 浏览器界面")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--provider", choices=["openai", "mock"], help="模型提供方")
    parser.add_argument("--workspace", default=str(package_root),
                        help="配置与会话所在目录，默认项目根目录")
    parser.add_argument("--no-open", action="store_true", help="不自动打开浏览器")
    args = parser.parse_args()

    workspace = Path(args.workspace).expanduser().resolve()
    config = Config.from_env(workspace, default_app_dir())
    if args.provider:
        config.provider = args.provider

    server = ZgentServer((args.host, args.port), config)
    url = f"http://{args.host}:{args.port}"
    skills = " / ".join(server.state.skills) or "无"
    print(f"Zgent Web · {url}")
    print(f"模型 {server.state.model_label} · 能力包 {skills}")
    print(f"工作区 {server.state.agent_root}")
    print("Ctrl+C 停止")

    if not args.no_open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()


if __name__ == "__main__":
    main()
