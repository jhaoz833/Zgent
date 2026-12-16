from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx

from . import __version__
from . import dev as dev_mode
from . import community as community_store
from . import lab as lab_store
from . import plays as plays_store
from .auth import SESSION_COOKIE, SESSION_TTL, AuthError, LocalAccounts
from .config import (
    MODEL_SETTING_KEYS,
    PROVIDER_PRESETS,
    Config,
    apply_provider_profile,
    default_app_dir,
    global_model_path,
    mask_secret,
    read_app_settings,
    read_global_model_settings,
    resolve_provider,
    write_app_settings,
    write_global_model_settings,
)
from .context import ContextBudget
from .events import Event
from .intent.llm import LLMIntentAnalyzer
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
from .providers import build_provider
from .skills import load_skills
from .tools.builtin import build_tools
from .tools.gateway import ToolGateway
from .tools.search import SearchSettings, configure_search, run_search
from .tools.todo import TodoList
from .updater import UpdateError, Updater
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
APP_SCRIPTS = {
    f"/{name}": WEB_DIR / name
    for name in (
        "app-core.js", "app-rail.js", "app-composer.js", "app-bench.js", "app-intro.js", "app-boot.js",
    )
}
MANIFEST_FILE = WEB_DIR / "manifest.webmanifest"
SERVICE_WORKER = WEB_DIR / "sw.js"
# 灵感实验室：独立页 + 静态资源，和主工作台同源共用登录态与工作区。
LAB_PAGE = WEB_DIR / "lab.html"
LAB_ASSETS = {
    f"/{name}": WEB_DIR / name
    for name in ("lab.css", "lab.js", "lab-galaxy.js")
}
ICON_SVG = WEB_DIR / "icon.svg"
ICON_192 = WEB_DIR / "icon-192.png"
ICON_512 = WEB_DIR / "icon-512.png"

APPROVAL_TIMEOUT = 180.0
MAX_TREE_ENTRIES = 800
MAX_PREVIEW_BYTES = 256 * 1024
MAX_IMAGE_BYTES = 4 * 1024 * 1024
MAX_PDF_BYTES = 8 * 1024 * 1024
IMAGE_MIME_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
    ".ico": "image/x-icon",
    ".svg": "image/svg+xml",
}
# 附件实际大小由项目设置 upload_max_mb 决定（默认 25 MB），这里是兜底硬上限：
# 附件要整份读进内存、再 base64 传输，再大就不是「给 Agent 的参考文件」而是把工作区当网盘。
MAX_UPLOAD_BYTES = 100 * 1024 * 1024

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico", ".svg", ".avif", ".tif", ".tiff"}


def classify_upload(name: str, data: bytes) -> str:
    """把附件分成 text / image / binary。

    分型不是为了拒绝，而是为了在注入 system prompt 时说真话：
    文本可以直接 read_file；图片和二进制读进模型只会得到乱码，必须明确告诉它「你看不了」，
    否则它会假装读过、开始编造内容。
    """
    if Path(name).suffix.lower() in IMAGE_SUFFIXES:
        return "image"
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return "binary"
    return "text"


# 数据清理只允许动 .zgent/ 下这几个运行时目录，其余一律拒绝。
_DATA_CLEAN_TARGETS = ("sessions", "memory", "tasks")
WEB_TOOLS = {"web_search", "fetch"}


def _visible_messages(session: Session) -> list[dict[str, Any]]:
    """前端要渲染的消息，带上它在会话文件里的位置，截断与分叉都按这个位置算。"""
    return [
        {"role": message.role, "content": message.content, "index": index}
        for index, message in enumerate(session.messages)
        if message.role in {"user", "assistant"} and message.content.strip()
    ]



def make_provider(config: Config):
    return build_provider(config)


class AppState:
    """一个项目的运行时状态：会话、记忆、配置、能力包与技能。"""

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
        # 意图分析的"体能"记录：连续超时说明这套服务跟不上，后续轮次自动缩短上限，
        # 不该让每个用户都为一次永远等不满的调用反复付 15 秒。
        self.intent_health: dict[str, int] = {"timeouts": 0}
        # 会话主线：session_id -> {"thread": str, "turns": int}。
        # 单轮意图每轮都变，主线才是「这段对话在做什么」，必须跨轮记住。
        self.intent_threads: dict[str, dict[str, Any]] = {}
        self.lock = threading.Lock()
        config.state_dir.mkdir(parents=True, exist_ok=True)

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
        """Agent 的工作根目录：就是项目目录本身。"""
        return Path(self.config.workspace)

    @property
    def work_workspace(self) -> Workspace:
        """文件面板用的工作区视图，.zgent/ 状态目录写保护。"""
        return Workspace(self.work_root, write_blocklist=(".zgent",))

    def intent_thread(self, session_id: str) -> dict[str, Any]:
        return self.intent_threads.get(session_id) or {"thread": "", "turns": 0}

    def remember_intent(self, session: Session, reading: dict[str, Any]) -> None:
        """记住本轮读数与会话主线，并追加落盘。

        落盘不只是持久化：每轮的「本轮意图 + 当时的主线」是分析意图演化的原始样本，
        没有这条流水，主线和轮次的关系只能事后猜。
        """
        kind = ""
        for item in reading.get("dimensions") or []:
            if item.get("name") == "change_kind":
                kind = str(item.get("value") or "")
                break
        record = {
            "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "thread": str(reading.get("thread") or ""),
            "turns": int(reading.get("thread_turns") or 0),
            "summary": str(reading.get("summary") or ""),
            "kind": kind,
            "confidence": round(float(reading.get("confidence") or 0), 4),
            "source": str(reading.get("source") or ""),
        }
        with self.lock:
            self.intent_threads[session.id] = {
                "thread": record["thread"],
                "turns": record["turns"],
            }
        try:
            path = self.config.state_dir / "intent" / f"{session.id}.jsonl"
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError:
            # 落盘失败不影响面板显示，下一轮仍能用内存里的主线。
            pass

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
            root = self.work_root if self.work_root.is_dir() else None
            registry = build_tools(root, TodoList(), project_dir=self.config.workspace)
            self._tool_catalog = ToolGateway(registry).describe()
        return self._tool_catalog

    def settings_payload(self) -> dict[str, Any]:
        config = self.config
        return {
            "provider": config.provider,
            "provider_id": config.provider_id,
            "model_configured": bool(config.provider_id)
            or global_model_path(config.app_state_dir).exists(),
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
            "project": self.project.to_dict() if self.project else {},
            "needs_workspace": self.project is None,
            "default_effort": config.default_effort,
            "default_permission": config.default_permission,
            "default_run_mode": config.default_run_mode,
            "default_web": config.default_web,
            "intent_panel": config.intent_panel,
            "intent_timeout": config.intent_timeout,
            "upload_max_mb": config.upload_max_mb,
            "work_root": str(self.work_root) if self.project else "",
            "workspace": str(config.workspace) if self.project else "",
            "version": __version__,
            "data_dir": str(config.app_state_dir),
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


WINDOWS_FOLDER_PICKER_SCRIPT = r"""param(
    [string]$OutFile,
    [string]$Title = "选择工作文件夹",
    [switch]$SelfTest
)
$ErrorActionPreference = 'Stop'

Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;

public static class ZgentFolderPicker
{
    [ComImport, Guid("42f85136-db7e-439c-85f1-e4075d135fc8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IFileDialog
    {
        [PreserveSig] int Show(IntPtr parent);
        void SetFileTypes(uint cFileTypes, IntPtr rgFilterSpec);
        void SetFileTypeIndex(uint iFileType);
        void GetFileTypeIndex(out uint piFileType);
        void Advise(IntPtr pfde, out uint pdwCookie);
        void Unadvise(uint dwCookie);
        void SetOptions(uint fos);
        void GetOptions(out uint pfos);
        void SetDefaultFolder(IShellItem psi);
        void SetFolder(IShellItem psi);
        void GetFolder(out IShellItem ppsi);
        void GetCurrentSelection(out IShellItem ppsi);
        void SetFileName([MarshalAs(UnmanagedType.LPWStr)] string pszName);
        void GetFileName([MarshalAs(UnmanagedType.LPWStr)] out string pszName);
        void SetTitle([MarshalAs(UnmanagedType.LPWStr)] string pszTitle);
        void SetOkButtonLabel([MarshalAs(UnmanagedType.LPWStr)] string pszText);
        void SetFileNameLabel([MarshalAs(UnmanagedType.LPWStr)] string pszLabel);
        void GetResult(out IShellItem ppsi);
        void AddPlace(IShellItem psi, int fdap);
        void SetDefaultExtension([MarshalAs(UnmanagedType.LPWStr)] string pszDefaultExtension);
        void Close(int hr);
        void SetClientGuid(ref Guid guid);
        void ClearClientData();
        void SetFilter(IntPtr pFilter);
    }

    [ComImport, Guid("43826d1e-e718-42ee-bc55-a1e261c37bfe"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IShellItem
    {
        void BindToHandler(IntPtr pbc, ref Guid bhid, ref Guid riid, out IntPtr ppv);
        void GetParent(out IShellItem ppsi);
        void GetDisplayName(uint sigdnName, out IntPtr ppszName);
        void GetAttributes(uint sfgaoMask, out uint psfgaoAttribs);
        void Compare(IShellItem psi, uint hint, out int piOrder);
    }

    [ComImport, Guid("DC1C5A9C-E88A-4dde-A5A1-60F82A20AEF7")]
    private class FileOpenDialog { }

    private const uint Options = 0x00000020u | 0x00000040u | 0x00000800u; // 选文件夹 | 只允许文件系统 | 路径必须存在

    public static void SelfCheck()
    {
        var dialog = (IFileDialog)new FileOpenDialog();
        dialog.SetOptions(Options);
        dialog.SetTitle("check");
    }

    public static string Pick(string title)
    {
        var dialog = (IFileDialog)new FileOpenDialog();
        dialog.SetOptions(Options);
        if (!string.IsNullOrEmpty(title)) dialog.SetTitle(title);
        dialog.SetOkButtonLabel("选择此文件夹");
        int hr = dialog.Show(IntPtr.Zero);
        if (hr == unchecked((int)0x800704C7)) return null; // 用户取消
        if (hr != 0) Marshal.ThrowExceptionForHR(hr);
        IShellItem item;
        dialog.GetResult(out item);
        IntPtr pointer;
        item.GetDisplayName(0x80058000u, out pointer); // SIGDN_FILESYSPATH
        try { return Marshal.PtrToStringUni(pointer); }
        finally { Marshal.FreeCoTaskMem(pointer); }
    }
}
'@

if ($SelfTest) {
    [ZgentFolderPicker]::SelfCheck()
    [IO.File]::WriteAllText($OutFile, "ok", (New-Object System.Text.UTF8Encoding($false)))
    exit 0
}

$selected = [ZgentFolderPicker]::Pick($Title)
if ($selected) {
    [IO.File]::WriteAllText($OutFile, $selected, (New-Object System.Text.UTF8Encoding($false)))
}
"""


def _choose_folder_dialog(title: str = "选择项目文件夹") -> str:
    """打开本机原生文件夹选择器；取消返回空字符串，平台不支持时抛 RuntimeError。

    Web 版和桌面版共用同一个本地服务，所以由服务端调用系统对话框，
    浏览器端只需要拿返回的绝对路径。Windows 使用 IFileOpenDialog（资源管理器样式），
    而不是老式的 Shell.Application.BrowseForFolder 文件夹树。
    """
    if os.name == "nt":
        workdir = Path(tempfile.mkdtemp(prefix="zgent-folder-"))
        script = workdir / "picker.ps1"
        target = workdir / "selected.txt"
        try:
            # 带 BOM 写出，保证 Windows PowerShell 5.1 按 UTF-8 解析中文。
            script.write_text(WINDOWS_FOLDER_PICKER_SCRIPT, encoding="utf-8-sig")
            try:
                completed = subprocess.run(
                    [
                        "powershell", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass",
                        "-File", str(script), str(target), title,
                    ],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=300,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except FileNotFoundError as exc:
                raise RuntimeError("未找到 PowerShell，无法打开文件夹选择器") from exc
            if completed.returncode != 0:
                raise RuntimeError(completed.stderr.strip() or "文件夹选择器启动失败")
            picked = target.read_text(encoding="utf-8").strip() if target.exists() else ""
            if picked and not Path(picked).is_dir():
                raise RuntimeError(f"选择的文件夹不存在：{picked}")
            return picked
        finally:
            shutil.rmtree(workdir, ignore_errors=True)
    if sys.platform == "darwin":
        try:
            completed = subprocess.run(
                ["osascript", "-e", f'POSIX path of (choose folder with prompt "{title}")'],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=300,
            )
        except FileNotFoundError as exc:
            raise RuntimeError("未找到 osascript，无法打开文件夹选择器") from exc
        picked = completed.stdout.strip() if completed.returncode == 0 else ""
        if picked and not Path(picked).is_dir():
            raise RuntimeError(f"选择的文件夹不存在：{picked}")
        return picked
    # Linux：优先 zenity，退而求其次 kdialog。两者都没有就明确报错。
    commands = [
        ["zenity", "--file-selection", "--directory", f"--title={title}"],
        ["kdialog", "--getexistingdirectory", str(Path.home()), f"--title={title}"],
    ]
    for argv in commands:
        try:
            completed = subprocess.run(
                argv,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=300,
            )
        except FileNotFoundError:
            continue
        picked = completed.stdout.strip() if completed.returncode == 0 else ""
        if picked and not Path(picked).is_dir():
            raise RuntimeError(f"选择的文件夹不存在：{picked}")
        return picked
    raise RuntimeError("未找到 zenity 或 kdialog，请手动输入文件夹路径")


# ------------------------------------------------ 内置目录浏览（不依赖系统对话框）
# 浏览器安全模型拿不到本地绝对路径；系统对话框又依赖 PowerShell/桌面会话，
# 在打包、无桌面、不同登录会话下都可能失效。这里由本地服务直接列目录，
# 前端做应用内选择器，路径来源不再依赖任何外部进程。

_DIR_LIST_LIMIT = 500


def _is_loopback_host(host: str) -> bool:
    return host in {"127.0.0.1", "::1", "localhost"}


def normalize_path_input(raw: str) -> Path:
    """把用户输入的路径清洗成 Path：去引号、空白，展开 ~ 与 %VAR%。"""
    text = str(raw or "").strip()
    while len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        text = text[1:-1].strip()
    text = os.path.expandvars(os.path.expanduser(text))
    if not text:
        raise ValueError("请输入文件夹路径")
    return Path(text)


def _root_entries() -> list[dict[str, str]]:
    """选择器的快捷入口：盘符 + 主目录。用 GetLogicalDrives 避免探测坏盘卡顿。"""
    roots: list[dict[str, str]] = []
    if os.name == "nt":
        try:
            import ctypes

            mask = ctypes.windll.kernel32.GetLogicalDrives()
            for index in range(26):
                if mask & (1 << index):
                    letter = chr(65 + index)
                    roots.append({"name": f"{letter}:", "path": f"{letter}:\\"})
        except Exception:
            pass
    if not roots:
        roots.append({"name": "/", "path": "/"})
    home = str(Path.home())
    if all(row["path"] != home for row in roots):
        roots.append({"name": "主目录", "path": home})
    return roots


def _list_subdirs(target: Path) -> tuple[list[dict[str, str]], bool]:
    """列出直接子目录，按名称排序；返回 (条目, 是否被截断)。"""
    entries: list[dict[str, str]] = []
    with os.scandir(target) as iterator:
        for entry in iterator:
            try:
                if not entry.is_dir():
                    continue
            except OSError:
                continue
            entries.append({"name": entry.name, "path": entry.path})
    entries.sort(key=lambda row: row["name"].casefold())
    truncated = len(entries) > _DIR_LIST_LIMIT
    return entries[:_DIR_LIST_LIMIT], truncated


class ProjectManager:
    """按工作区切换运行时状态。

    每个工作区一套独立的 AppState：会话、配置、记忆都不串。
    工作区注册表放在应用级目录，不随工作区切换而移动。
    """

    def __init__(self, base: Config, auto_add: bool = True) -> None:
        self.base = base
        self.auto_add = auto_add
        self.registry = ProjectRegistry.load(base.app_state_dir)
        self._states: dict[str, AppState] = {}
        self._placeholder: AppState | None = None
        if auto_add and not self.registry.projects:
            self.registry.add(base.workspace)
            self.registry.set_active(self.registry.projects[0].id)
            self.registry.save()

    # ------------------------------------------------------------------ 取状态

    def placeholder(self) -> AppState:
        """没有选中工作区时的临时状态：只用于设置页等只读接口。"""
        if self._placeholder is None:
            self._placeholder = AppState(self.base, project=None)
        return self._placeholder

    def state(self, project_id: str | None = None) -> AppState:
        """拿到指定工作区（缺省为当前工作区）的运行时状态。"""
        target = project_id or self.registry.active_id
        if target and target in self._states:
            return self._states[target]
        project = self.registry.get(target) if target else None
        if project is None:
            project = self.registry.active
        if project is None:
            if self.auto_add:
                # 兼容旧行为：测试/自检默认把启动目录当成第一个工作区。
                project = self.registry.add(self.base.workspace)
                self.registry.set_active(project.id)
                self.registry.save()
            else:
                return self.placeholder()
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

    def any_running(self) -> bool:
        """是否有工作区仍在跑任务；更新安装前用它做忙碌保护。"""
        return any(bool(state.running) for state in self._states.values())

    def reconfigure_cached(self, skip: str = "") -> None:
        """模型切换后把已经打开的其他工作区也换成同一套配置。

        运行中的任务手里握着旧的 provider 引用，不受影响；后续新任务立即用新模型。
        """
        for project_id, state in list(self._states.items()):
            if project_id == skip or state.project is None:
                continue
            try:
                state.reconfigure(self.base.for_project(Path(state.project.path)))
            except (OSError, ValueError):
                continue

    def session_groups(self, limit: int = 30) -> list[dict[str, Any]]:
        """每个工作区带一小组最近会话，供左栏按工作区嵌套渲染。"""
        groups: list[dict[str, Any]] = []
        for project in self.registry.list():
            sessions: list[dict[str, Any]] = []
            if not project.missing:
                try:
                    config = self.base.for_project(Path(project.path))
                    sessions = list_sessions(config.sessions_dir, limit=limit)
                except (OSError, ValueError):
                    sessions = []
            # 带上运行标记，左栏可以给正在生成的会话加一个脉冲点。
            cached = self._states.get(project.id)
            running_ids = set(cached.running) if cached is not None else set()
            for item in sessions:
                item["running"] = item["id"] in running_ids
            groups.append({
                **project.to_dict(),
                "active": project.id == self.registry.active_id,
                "sessions": sessions,
            })
        return groups

    def add(self, path: Path, name: str = "") -> dict[str, Any]:
        """登记新项目：复制当前项目的配置过去，免得每次都要重填密钥。"""
        current = self.state()
        project = self.registry.add(path, name)
        if not self.registry.active_id:
            self.registry.set_active(project.id)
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

    def create(self, parent: Path, name: str) -> dict[str, Any]:
        """在 parent 下新建项目目录并登记；配置沿用当前项目。"""
        current = self.state()
        project = self.registry.create(parent, name)
        if not self.registry.active_id:
            self.registry.set_active(project.id)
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

    def update(self, project_id: str, name: str = "", path: str = "") -> dict[str, Any]:
        """改名或重定位；两个字段都为空时报错。"""
        project = self.registry.get(project_id)
        if project is None:
            raise KeyError(f"项目不存在：{project_id}")
        new_name = str(name or "").strip()
        new_path = str(path or "").strip()
        if not new_name and not new_path:
            raise ValueError("没有要更新的字段")
        old_id = project.id
        if new_name:
            self.registry.rename(old_id, new_name)
        if new_path:
            cached = self._states.get(old_id)
            if cached is not None and cached.running:
                raise RuntimeError("项目有任务正在运行，不能重新定位")
            target = Path(new_path).expanduser().resolve()
            if str(target) != project.path:
                self.registry.relocate(old_id, target)
                self._states.pop(old_id, None)
        self.registry.save()
        return project.to_dict()

    def purge(self, project_id: str) -> bool:
        """先删项目的 .zgent 运行时数据，再从注册表摘掉；源码不动。"""
        cached = self._states.get(project_id)
        if cached is not None and cached.running:
            raise RuntimeError("项目有任务正在运行，不能清理运行时数据")
        if not self.registry.purge_state(project_id):
            return False
        # 复用 remove：它会把状态缓存一并清掉，并把注册表落盘。
        return self.remove(project_id)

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


def _dir_stats(path: Path) -> dict[str, Any]:
    """统计目录里的文件数与总字节数；目录不存在时返回全零。"""
    if not path.is_dir():
        return {"count": 0, "bytes": 0}
    count = 0
    total = 0
    for item in path.rglob("*"):
        if not item.is_file():
            continue
        count += 1
        try:
            total += item.stat().st_size
        except OSError:
            pass
    return {"count": count, "bytes": total}


class ZgentServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(
        self,
        address: tuple[str, int],
        config: Config,
        auto_add_workspace: bool = True,
        dev: bool = False,
        dev_watch_dir: Path | None = None,
    ) -> None:
        super().__init__(address, Handler)
        self.projects = ProjectManager(config, auto_add=auto_add_workspace)
        # 本地账户放在应用级状态目录，所有工作区共用一份。
        self.accounts = LocalAccounts(config.app_state_dir)
        # 自动更新配置与暂存包也放在应用级目录。
        self.updater = Updater(config.app_state_dir)
        # 搜索源顺序与代理同样是应用级配置。
        self.search_settings = SearchSettings(config.app_state_dir)
        configure_search(self.search_settings.payload())
        # 开发模式（--dev）：监听前端源码改动并给 HTML 注入自动刷新脚本；
        # 发布运行时为 None，/__dev/* 路由一律 404。
        self.dev = dev_mode.DevWatcher(dev_watch_dir or WEB_DIR) if dev else None
        if self.dev is not None:
            self.dev.start()

    def server_close(self) -> None:
        watcher = getattr(self, "dev", None)
        if watcher is not None:
            watcher.stop()
        super().server_close()

    @property
    def state(self) -> AppState:
        """当前项目的运行时状态（兼容旧代码里 server.state 的写法）。"""
        return self.projects.state()

    def bootstrap(self, session_id: str | None = None, project_id: str | None = None) -> dict[str, Any]:
        if self.projects.registry.active is None:
            state = self.projects.state(project_id)
            return {
                "model": state.model_label,
                "workspace": "",
                "work_root": "",
                "project": {},
                "projects": self.projects.payload(),
                "session": "",
                "running": False,
                "messages": [],
                "todos": None,
                "tools": [],
                "usage": None,
                "context_tokens": state.config.context_tokens,
                "provider": state.config.provider,
                "model_configured": bool(state.config.provider_id)
                or global_model_path(state.config.app_state_dir).exists(),
                "defaults": {
                    "effort": state.config.default_effort,
                    "permission": state.config.default_permission,
                    "run_mode": state.config.default_run_mode,
                    "web": state.config.default_web,
                },
                "skills": [
                    {"name": skill.name, "description": skill.description}
                    for skill in state.skills.values()
                ],
                "needs_workspace": True,
            }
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
        history = _visible_messages(session)
        todos = state.todos_for(session.id)
        return {
            "model": state.model_label,
            "workspace": str(state.config.workspace),
            "work_root": str(state.work_root),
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
            "defaults": {
                "effort": state.config.default_effort,
                "permission": state.config.default_permission,
                "run_mode": state.config.default_run_mode,
                "web": state.config.default_web,
            },
            "skills": [
                {"name": skill.name, "description": skill.description}
                for skill in state.skills.values()
            ],
            "needs_workspace": False,
        }


class Handler(BaseHTTPRequestHandler):
    server: ZgentServer

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send_json(
        self,
        data: dict[str, Any],
        status: int = 200,
        headers: dict[str, str] | None = None,
    ) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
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
        # 只有 --dev 模式且是本机回环客户端才注入热更新脚本；手机/平板访问和发布运行都不注入。
        if path.suffix == ".html":
            watcher = getattr(self.server, "dev", None)
            if watcher is not None and self._client_is_loopback():
                body = watcher.inject(body.decode("utf-8", errors="replace")).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _dev_enabled(self) -> bool:
        """--dev 热更新只对本机回环客户端开放；未开 --dev 时一律当作不存在。"""
        if getattr(self.server, "dev", None) is None:
            return False
        return self._client_is_loopback()

    def _send_dev_script(self) -> None:
        body = dev_mode.RELOAD_JS.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/javascript; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    # ---------------------------------------------------------------- 本地账户
    @staticmethod
    def _header_host(value: str) -> str:
        text = (value or "").strip().lower()
        if text.startswith("["):
            end = text.find("]")
            return text[: end + 1] if end != -1 else text
        return text.split(":")[0]

    def _host_allowed(self) -> bool:
        """绑定在回环地址时只接受回环 Host，挡住 DNS rebinding。"""
        bind_host = str(self.server.server_address[0]) if self.server.server_address else ""
        if not _is_loopback_host(bind_host):
            return True
        hostname = self._header_host(self.headers.get("Host") or "")
        return hostname in {"127.0.0.1", "localhost", "::1", "[::1]"}

    def _origin_allowed(self) -> bool:
        """状态变更请求校验 Origin / Sec-Fetch-Site，挡住跨站表单和 fetch。"""
        origin = (self.headers.get("Origin") or "").strip()
        hostname = self._header_host(self.headers.get("Host") or "")
        if origin:
            if origin.lower() == "null":
                return False
            parsed = urlparse(origin)
            if parsed.scheme not in {"http", "https"}:
                return False
            origin_host = (parsed.hostname or "").lower()
            if origin_host != hostname:
                loopback = {"127.0.0.1", "localhost", "::1"}
                if not (origin_host in loopback and hostname in loopback):
                    return False
        fetch_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if fetch_site and fetch_site not in {"same-origin", "none"}:
            return False
        return True

    def _session_token(self) -> str:
        """优先读 Authorization，其次读会话 Cookie。"""
        header = self.headers.get("Authorization") or ""
        if header.lower().startswith("bearer "):
            return header[7:].strip()
        raw = self.headers.get("Cookie") or ""
        for part in raw.split(";"):
            name, _, value = part.strip().partition("=")
            if name == SESSION_COOKIE:
                return value.strip()
        return ""

    @staticmethod
    def _session_cookie(token: str, max_age: int = SESSION_TTL) -> str:
        return (
            f"{SESSION_COOKIE}={token}; Path=/; HttpOnly; "
            f"SameSite=Lax; Max-Age={max_age}"
        )

    def _client_is_loopback(self) -> bool:
        host = self.client_address[0] if self.client_address else ""
        return _is_loopback_host(host)

    def _auth_guard(self) -> bool:
        """有账户时所有业务 API 必须带有效会话；首次设置阶段保持开放。"""
        accounts = self.server.accounts
        if not accounts.has_account():
            return True
        if accounts.account_for_token(self._session_token()) is not None:
            return True
        self._send_json({"error": "请先登录", "code": "unauthorized"}, 401)
        return False

    def _handle_auth(self, route: str, payload: dict[str, Any]) -> None:
        accounts = self.server.accounts
        if route == "/api/auth/register":
            if not self._client_is_loopback():
                self._send_json({"error": "请在本机完成首次账户创建"}, 403)
                return
            try:
                account, token = accounts.register(
                    str(payload.get("email") or ""),
                    str(payload.get("password") or ""),
                )
            except AuthError as exc:
                self._send_json({"error": str(exc), "code": exc.code}, exc.status)
                return
            self._send_json(
                {"account": account},
                headers={"Set-Cookie": self._session_cookie(token)},
            )
            return
        if route == "/api/auth/login":
            try:
                account, token = accounts.login(
                    str(payload.get("email") or ""),
                    str(payload.get("password") or ""),
                )
            except AuthError as exc:
                self._send_json({"error": str(exc), "code": exc.code}, exc.status)
                return
            self._send_json(
                {"account": account},
                headers={"Set-Cookie": self._session_cookie(token)},
            )
            return
        if route == "/api/auth/logout":
            accounts.logout(self._session_token())
            self._send_json(
                {"ok": True},
                headers={"Set-Cookie": self._session_cookie("", 0)},
            )
            return
        if route == "/api/auth/password":
            try:
                account = accounts.change_password(
                    self._session_token(),
                    str(payload.get("current") or ""),
                    str(payload.get("next") or ""),
                )
            except AuthError as exc:
                self._send_json({"error": str(exc), "code": exc.code}, exc.status)
                return
            self._send_json({"account": account})
            return
        if route == "/api/auth/reset":
            if not self._client_is_loopback():
                self._send_json({"error": "只允许在本机重置账户"}, 403)
                return
            if str(payload.get("confirm") or "") != "reset":
                self._send_json({"error": "缺少确认参数", "code": "confirm_required"}, 400)
                return
            accounts.reset()
            self._send_json(
                {"ok": True},
                headers={"Set-Cookie": self._session_cookie("", 0)},
            )
            return
        self._send_json({"error": "not found"}, 404)

    def do_GET(self) -> None:
        route, _, query = self.path.partition("?")
        params = parse_qs(query)
        if not self._host_allowed():
            self._send_json({"error": "请求来源不被允许", "code": "host_rejected"}, 403)
            return
        # 静态页面始终可读：登录遮挡层需要先加载出来。
        if route.startswith("/api/") and not route.startswith("/api/auth/"):
            if not self._auth_guard():
                return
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
        elif route in APP_SCRIPTS:
            self._send_file(APP_SCRIPTS[route])
        elif route in {"/lab", "/lab/"}:
            self._send_file(LAB_PAGE)
        elif route in LAB_ASSETS:
            self._send_file(LAB_ASSETS[route])
        elif route == "/__dev/version" and self._dev_enabled():
            self._send_json({"token": self.server.dev.token()}, headers={"Cache-Control": "no-store"})
        elif route == "/__dev/reload.js" and self._dev_enabled():
            self._send_dev_script()
        elif route == "/api/lab/state":
            self._send_json(lab_store.state_payload(state))
        elif route == "/api/lab/community":
            try:
                base = community_store.fudao_base()
                plays = community_store.fetch_catalog(base)
            except community_store.CommunityError as exc:
                self._send_json({"error": str(exc)}, exc.status)
                return
            self._send_json({"base": base, "plays": plays})
        elif route == "/api/lab/export/draft":
            if state.project is None:
                self._send_json({"error": "请先在工作台选择一个工作区"}, 409)
                return
            rel = (params.get("path") or [""])[0]
            try:
                draft = plays_store.draft_payload(Path(state.config.workspace), rel)
            except plays_store.PlayError as exc:
                self._send_json({"error": str(exc)}, 400)
                return
            self._send_json(draft)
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
        elif route == "/api/auth/status":
            self._send_json(self.server.accounts.status(self._session_token()))
        elif route == "/api/update/status":
            self._send_json(self.server.updater.payload())
        elif route == "/api/search/settings":
            self._send_json({
                **self.server.search_settings.payload(),
                "available": ["baidu", "bing", "duckduckgo"],
            })
        elif route == "/api/settings":
            self._send_json(state.settings_payload())
        elif route == "/api/projects":
            self._send_json(self.server.projects.payload())
        elif route == "/api/fs/dirs":
            self._list_directories(params)
        elif route == "/api/providers":
            self._send_json(self._providers_payload())
        elif route == "/api/data/stats":
            self._send_json(self._data_stats(state))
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
                    "effort": state.config.default_effort,
                    "permission": state.config.default_permission,
                    "run_mode": state.config.default_run_mode,
                    "web": state.config.default_web,
                },
            })
        elif route == "/api/bootstrap":
            requested = (params.get("session") or [None])[0]
            self._send_json(self.server.bootstrap(requested, project_id))
        elif route == "/api/tools":
            self._send_json({"tools": [] if state.project is None else state.tool_catalog()})
        elif route == "/api/sessions":
            sessions = [] if state.project is None else list_sessions(state.config.sessions_dir)
            self._send_json({"sessions": sessions})
        elif route == "/api/sessions/all":
            self._send_json({"groups": self.server.projects.session_groups()})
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
                    "messages": _visible_messages(session),
                })
        elif route == "/api/files":
            if state.project is None:
                self._send_json({"root": "", "entries": [], "truncated": False})
                return
            entries = _tree_entries(state.work_root)
            self._send_json({
                "root": str(state.work_root),
                "entries": entries,
                "truncated": len(entries) >= MAX_TREE_ENTRIES,
            })
        elif route == "/api/file":
            relative = (params.get("path") or [""])[0]
            self._read_workspace_file(relative, state)
        else:
            self._send_json({"error": "not found"}, 404)

    def _read_workspace_file(self, relative: str, state: AppState | None = None) -> None:
        state = state or self.server.state
        if state.project is None:
            self._send_json({"error": "请先选择一个工作区"}, 409)
            return
        if not relative:
            self._send_json({"error": "缺少 path 参数"}, 400)
            return
        normalized = relative.replace("\\", "/").strip()
        while normalized.startswith("./"):
            normalized = normalized[2:]
        if normalized == ".zgent" or normalized.startswith(".zgent/"):
            self._send_json({"error": "状态目录不允许预览"}, 403)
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
            stat = target.stat()
            suffix = target.suffix.lower()
            if suffix in IMAGE_MIME_TYPES and stat.st_size <= MAX_IMAGE_BYTES:
                raw = target.read_bytes()
                mime = IMAGE_MIME_TYPES[suffix]
                self._send_json({
                    "path": relative,
                    "size": stat.st_size,
                    "modified_at": stat.st_mtime,
                    "truncated": False,
                    "kind": "image",
                    "mime": mime,
                    "data_url": f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}",
                })
                return
            if suffix == ".pdf" and stat.st_size <= MAX_PDF_BYTES:
                raw = target.read_bytes()
                self._send_json({
                    "path": relative,
                    "size": stat.st_size,
                    "modified_at": stat.st_mtime,
                    "truncated": False,
                    "kind": "pdf",
                    "mime": "application/pdf",
                    "data_url": f"data:application/pdf;base64,{base64.b64encode(raw).decode('ascii')}",
                })
                return
            raw = target.read_bytes()[:MAX_PREVIEW_BYTES]
        except OSError as exc:
            self._send_json({"error": f"读取失败：{exc}"}, 500)
            return
        if b"\x00" in raw:
            self._send_json({
                "path": relative,
                "size": stat.st_size,
                "modified_at": stat.st_mtime,
                "truncated": False,
                "kind": "binary",
                "message": "二进制文件，暂不支持预览",
            })
            return
        # 截断可能切在 UTF-8 多字节字符中间，用 replace 兜底，避免误判为二进制。
        text = raw.decode("utf-8", errors="replace")
        if text.startswith("\ufeff"):
            text = text[1:]
        self._send_json({
            "path": relative,
            "size": stat.st_size,
            "modified_at": stat.st_mtime,
            "truncated": stat.st_size > MAX_PREVIEW_BYTES,
            "kind": "text",
            "language": suffix.lstrip("."),
            "content": text,
        })


    def do_POST(self) -> None:
        route = self.path.split("?", 1)[0]
        if not self._host_allowed() or not self._origin_allowed():
            self._send_json({"error": "跨站请求被拒绝", "code": "origin_rejected"}, 403)
            return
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

        if route.startswith("/api/auth/"):
            self._handle_auth(route, payload)
            return
        if not self._auth_guard():
            return

        project_id = str(payload.get("project") or "") or None
        state = self.server.projects.state(project_id)

        if route == "/api/lab/import":
            if state.project is None:
                self._send_json({"error": "请先在工作台选择一个工作区，导入的原型才有地方放"}, 409)
                return
            ref = str(payload.get("slug") or payload.get("url") or payload.get("ref") or "")
            try:
                result = community_store.import_play(Path(state.config.workspace), ref)
            except community_store.CommunityError as exc:
                self._send_json({"error": str(exc)}, exc.status)
                return
            result["state"] = lab_store.state_payload(state)
            self._send_json(result)
        elif route == "/api/lab/export":
            if state.project is None:
                self._send_json({"error": "请先在工作台选择一个工作区"}, 409)
                return
            try:
                manifest, _files, archive = plays_store.export_bundle(
                    Path(state.config.workspace), str(payload.get("path") or ""), payload
                )
            except plays_store.PlayChecksFailed as exc:
                self._send_json({"error": str(exc), "checks": exc.checks, "failed": exc.failed}, 400)
                return
            except plays_store.PlayError as exc:
                self._send_json({"error": str(exc)}, 400)
                return
            filename = f"{manifest['slug']}-fudao-play.zip"
            passed = sum(1 for item in manifest["verify"]["checks"] if item["ok"])
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Length", str(len(archive)))
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Zgent-Play-Slug", manifest["slug"])
            self.send_header("X-Zgent-Play-Checks", f"{passed}/{len(manifest['verify']['checks'])}")
            self.end_headers()
            self.wfile.write(archive)
        elif route == "/api/lab/inspirations":
            if state.project is None:
                self._send_json({"error": "请先在工作台选择一个工作区，灵感才有地方入册"}, 409)
                return
            workspace = Path(state.config.workspace)
            try:
                record = lab_store.add_inspiration(
                    workspace,
                    text=str(payload.get("text") or ""),
                    source=str(payload.get("source") or "note"),
                    module=str(payload.get("module") or ""),
                    meta=payload.get("meta") if isinstance(payload.get("meta"), dict) else None,
                )
            except ValueError as exc:
                self._send_json({"error": str(exc)}, 400)
                return
            self._send_json({
                "inspiration": record,
                "inspirations": lab_store.load_inspirations(workspace),
            })
        elif route == "/api/session":
            if state.project is None:
                self._send_json({"error": "请先选择一个工作区"}, 409)
                return
            session = state.create_session()
            self._send_json({"session": session.id})
        elif route == "/api/dialog/directory":
            self._choose_directory()
        elif route == "/api/projects":
            self._add_project(payload)
        elif route == "/api/projects/activate":
            self._activate_project(payload)
        elif (match := re.fullmatch(r"/api/projects/([0-9a-f]{6,32})", route)):
            if not self.server.projects.remove(match.group(1)):
                self._send_json({"error": "项目不存在"}, 404)
            else:
                self._send_json({"removed": match.group(1), **self.server.projects.payload()})
        elif (match := re.fullmatch(r"/api/sessions/([^/]+)/(title|delete|truncate|fork)", route)):
            session_id, action = match.group(1), match.group(2)
            if action == "title":
                title = str(payload.get("title") or "").strip()
                if not state.rename_session(session_id, title):
                    self._send_json({"error": "会话不存在"}, 404)
                else:
                    self._send_json({"session": session_id, "title": " ".join(title.split())[:60]})
            elif action == "truncate":
                self._truncate_session(session_id, payload, state)
            elif action == "fork":
                self._fork_session(session_id, payload, state)
            elif not state.delete_session(session_id):
                self._send_json({"error": "会话不存在"}, 404)
            else:
                state.todos.pop(session_id, None)
                self._send_json({"deleted": session_id})
        elif route == "/api/upload":
            self._upload(payload, state)
        elif (match := re.fullmatch(r"/api/approvals/([0-9a-f]{6,32})", route)):
            self._resolve_approval(match.group(1), bool(payload.get("approved")), state)
        elif route == "/api/chat":
            self._chat(payload)
        elif route == "/api/steer":
            self._steer(payload)
        elif route == "/api/cancel":
            self._cancel_run(payload)
        elif route == "/api/providers":
            self._save_provider(payload, state)
        elif route == "/api/data/clean":
            self._clean_data(payload, state)
        elif route == "/api/settings":
            self._save_settings(payload)
        elif route == "/api/settings/test":
            self._test_settings(payload, state)
        elif route == "/api/settings/reset":
            self._reset_settings(state)
        elif route == "/api/settings/restore":
            self._restore_settings(state)
        elif route == "/api/search/settings":
            try:
                data = self.server.search_settings.save(
                    payload.get("providers"),
                    payload.get("proxy"),
                )
            except ValueError as exc:
                self._send_json({"error": str(exc)}, 400)
                return
            configure_search(data)
            self._send_json({**data, "available": ["baidu", "bing", "duckduckgo"]})
        elif route == "/api/search/test":
            query = str(payload.get("query") or "").strip() or "人工智能 市场规模"
            try:
                results = json.loads(asyncio.run(run_search(query, 5)))
            except Exception as exc:
                self._send_json({"error": str(exc)}, 502)
                return
            self._send_json({"query": query, "results": results})
        elif route == "/api/update/check":
            try:
                data = self.server.updater.start_check(
                    manifest_url=payload.get("manifest_url") if "manifest_url" in payload else None,
                    channel=payload.get("channel") if "channel" in payload else None,
                )
            except UpdateError as exc:
                self._send_json({"error": str(exc)}, 400)
                return
            self._send_json(data)
        elif route == "/api/update/download":
            self._send_json(self.server.updater.start_download())
        elif route == "/api/update/apply":
            if self.server.projects.any_running():
                self._send_json({"error": "还有任务在运行，请先停止或等待完成再更新"}, 409)
                return
            try:
                self.server.updater.apply()
            except UpdateError as exc:
                self._send_json({"error": str(exc)}, 400)
                return
            self._send_json({"ok": True})
        else:
            self._send_json({"error": "not found"}, 404)

    def do_DELETE(self) -> None:
        """把项目从注册表里摘掉；purge=1 时先删掉它的 .zgent 运行时数据。

        项目源码目录永远不删。
        """
        route, _, query = self.path.partition("?")
        if not self._host_allowed() or not self._origin_allowed():
            self._send_json({"error": "跨站请求被拒绝", "code": "origin_rejected"}, 403)
            return
        if not self._auth_guard():
            return
        lab_match = re.fullmatch(r"/api/lab/inspirations/([A-Za-z0-9_-]{1,40})", route)
        if lab_match:
            params = parse_qs(query)
            state = self.server.projects.state((params.get("project") or [None])[0])
            if state.project is None:
                self._send_json({"error": "请先选择工作区"}, 409)
                return
            workspace = Path(state.config.workspace)
            if not lab_store.delete_inspiration(workspace, lab_match.group(1)):
                self._send_json({"error": "灵感不存在或已被移除"}, 404)
                return
            self._send_json({
                "deleted": lab_match.group(1),
                "inspirations": lab_store.load_inspirations(workspace),
            })
            return
        provider = re.fullmatch(r"/api/providers/([^/]+)", route)
        if provider:
            self._delete_provider(provider.group(1))
            return
        params = parse_qs(query)
        purge = (params.get("purge") or [""])[0].strip().lower() in {"1", "true", "yes"}
        match = re.fullmatch(r"/api/projects/([0-9a-f]{6,32})", route)
        if not match:
            self._send_json({"error": "not found"}, 404)
            return
        project_id = match.group(1)
        if purge:
            try:
                if not self.server.projects.purge(project_id):
                    self._send_json({"error": "项目不存在"}, 404)
                    return
            except RuntimeError as exc:
                self._send_json({"error": str(exc)}, 409)
                return
            except OSError as exc:
                self._send_json({"error": f"清理失败：{exc}"}, 500)
                return
            self._send_json({"removed": project_id, "purged": True, **self.server.projects.payload()})
            return
        if not self.server.projects.remove(project_id):
            self._send_json({"error": "项目不存在"}, 404)
            return
        self._send_json({"removed": project_id, "purged": False, **self.server.projects.payload()})

    def do_PATCH(self) -> None:
        """只支持一件事：改 /api/projects/{id} 的名字或路径。"""
        route = self.path.split("?", 1)[0]
        if not self._host_allowed() or not self._origin_allowed():
            self._send_json({"error": "跨站请求被拒绝", "code": "origin_rejected"}, 403)
            return
        if not self._auth_guard():
            return
        match = re.fullmatch(r"/api/projects/([0-9a-f]{6,32})", route)
        if not match:
            self._send_json({"error": "not found"}, 404)
            return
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
        try:
            project = self.server.projects.update(
                match.group(1),
                name=str(payload.get("name") or ""),
                path=str(payload.get("path") or ""),
            )
        except KeyError:
            self._send_json({"error": "项目不存在"}, 404)
            return
        except RuntimeError as exc:
            self._send_json({"error": str(exc)}, 409)
            return
        except (ValueError, NotADirectoryError) as exc:
            self._send_json({"error": str(exc)}, 400)
            return
        self._send_json({"project": project, **self.server.projects.payload()})

    def _list_directories(self, params: dict[str, list[str]]) -> None:
        """应用内目录浏览器：只列目录，不读文件；仅限本机调用。"""
        host = self.client_address[0] if self.client_address else ""
        if not _is_loopback_host(host):
            self._send_json({"error": "只允许本机浏览文件夹"}, 403)
            return
        raw = (params.get("path") or [""])[0]
        if not raw.strip():
            self._send_json({
                "path": "",
                "parent": "",
                "home": str(Path.home()),
                "roots": _root_entries(),
                "entries": [],
                "truncated": False,
            })
            return
        try:
            target = normalize_path_input(raw)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, 400)
            return
        if not target.exists():
            self._send_json(
                {"error": f"目录不存在：{target}", "code": "not_found", "path": str(target)},
                404,
            )
            return
        if not target.is_dir():
            self._send_json(
                {"error": f"这不是文件夹：{target}", "code": "not_dir", "path": str(target)},
                400,
            )
            return
        try:
            target = target.resolve()
            entries, truncated = _list_subdirs(target)
        except PermissionError:
            self._send_json(
                {"error": f"没有权限读取：{target}", "code": "denied", "path": str(target)},
                403,
            )
            return
        except OSError as exc:
            self._send_json(
                {"error": f"读取目录失败：{exc}", "code": "os_error", "path": str(target)},
                500,
            )
            return
        parent = str(target.parent) if target.parent != target else ""
        self._send_json({
            "path": str(target),
            "parent": parent,
            "home": str(Path.home()),
            "roots": _root_entries(),
            "entries": entries,
            "truncated": truncated,
        })

    def _choose_directory(self) -> None:
        """本机原生文件夹选择器：只允许 loopback 客户端调用。"""
        host = self.client_address[0] if self.client_address else ""
        if not _is_loopback_host(host):
            self._send_json({"error": "只允许本机使用文件夹选择器"}, 403)
            return
        try:
            path = _choose_folder_dialog()
        except RuntimeError as exc:
            self._send_json({"error": str(exc)}, 501)
            return
        except Exception as exc:
            self._send_json({"error": f"打开文件夹选择器失败：{exc}"}, 500)
            return
        self._send_json({"path": path, "cancelled": not bool(path)})

    def _add_project(self, payload: dict[str, Any]) -> None:
        """登记一个新项目：attach 已有目录（默认），或 create 新建目录。"""
        mode = str(payload.get("mode") or "attach").strip().lower()
        if mode == "create":
            raw_parent = str(payload.get("parent") or "").strip()
            if not raw_parent:
                self._send_json({"error": "缺少父目录"}, 400)
                return
            try:
                parent = normalize_path_input(raw_parent)
            except ValueError as exc:
                self._send_json({"error": str(exc)}, 400)
                return
            try:
                project = self.server.projects.create(
                    parent, str(payload.get("name") or "")
                )
            except (ValueError, NotADirectoryError) as exc:
                self._send_json({"error": str(exc)}, 400)
                return
            self._send_json({"project": project, **self.server.projects.payload()})
            return
        raw_path = str(payload.get("path") or "").strip()
        if not raw_path:
            self._send_json({"error": "缺少项目路径"}, 400)
            return
        try:
            target = normalize_path_input(raw_path)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, 400)
            return
        if not target.exists():
            self._send_json({"error": f"目录不存在：{target}"}, 400)
            return
        if not target.is_dir():
            self._send_json({"error": f"这不是文件夹：{target}"}, 400)
            return
        name = sanitize_name(str(payload.get("name") or ""), target.name or "项目")
        project = self.server.projects.add(target, name)
        self._send_json({"project": project, **self.server.projects.payload()})

    def _activate_project(self, payload: dict[str, Any]) -> None:
        """切换当前项目：会话、配置、记忆整套跟着换。"""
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


    def _truncate_session(self, session_id: str, payload: dict[str, Any], state: AppState) -> None:
        """只保留前 keep 条消息：重新生成与编辑重发都要先丢掉后半段。"""
        session = state.load_session(session_id)
        if session is None:
            self._send_json({"error": "会话不存在"}, 404)
            return
        try:
            keep = int(payload.get("keep", 0))
        except (TypeError, ValueError):
            self._send_json({"error": "keep 必须是整数"}, 400)
            return
        kept = session.truncate(keep)
        self._send_json({
            "session": session.id,
            "kept": kept,
            "messages": _visible_messages(session),
        })

    def _fork_session(self, session_id: str, payload: dict[str, Any], state: AppState) -> None:
        """从某条消息分叉出新会话：原会话不动，探索另一条路时不污染已有上下文。"""
        session = state.load_session(session_id)
        if session is None:
            self._send_json({"error": "会话不存在"}, 404)
            return
        try:
            keep = int(payload.get("keep", len(session.messages)))
        except (TypeError, ValueError):
            self._send_json({"error": "keep 必须是整数"}, 400)
            return
        clone = session.fork(keep)
        with state.lock:
            state.sessions[clone.id] = clone
        self._send_json({
            "session": clone.id,
            "messages": _visible_messages(clone),
        })

    def _upload(self, payload: dict[str, Any], state: AppState) -> None:
        """把附件写进项目 .zgent/uploads。

        文本类 Agent 可直接 read_file；图片与其它二进制也允许上传（用户要在文件面板
        预览、或作为素材放进工作区），但注入提示时会标注成「读不出内容」。
        """
        if state.project is None:
            self._send_json({"error": "请先选择一个工作区"}, 409)
            return
        name = str(payload.get("name") or "").strip()
        raw = payload.get("content_base64")
        if not name or not isinstance(raw, str):
            self._send_json({"error": "缺少文件名或内容"}, 400)
            return
        try:
            data = base64.b64decode(raw, validate=True)
        except ValueError:
            self._send_json({"error": "文件内容不是合法的 base64"}, 400)
            return
        if not data:
            self._send_json({"error": "文件是空的"}, 400)
            return

        limit = min(max(1, int(state.config.upload_max_mb)) * 1024 * 1024, MAX_UPLOAD_BYTES)
        if len(data) > limit:
            self._send_json(
                {"error": f"文件超过上限（{limit // (1024 * 1024)} MB），可在设置里调整"}, 413
            )
            return

        kind = classify_upload(name, data)
        safe = re.sub(r"[^\w.\-]+", "_", Path(name).name)[:80] or "file.txt"
        uploads = state.config.state_dir / "uploads"
        uploads.mkdir(parents=True, exist_ok=True)
        target = uploads / f"{time.strftime('%H%M%S')}-{safe}"
        try:
            target.write_bytes(data)
        except OSError as exc:
            self._send_json({"error": f"写入失败：{exc}"}, 500)
            return
        root = state.work_root
        relative = target.relative_to(root).as_posix() if root in target.parents else str(target)
        result = {
            "name": safe,
            "path": relative,
            "size": len(data),
            "kind": kind,
        }
        if kind == "text":
            result["lines"] = data.decode("utf-8").count("\n") + 1
        self._send_json(result)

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

    def _steer(self, payload: dict[str, Any]) -> None:
        """运行中插话：跨线程投进该会话 Agent 的收件箱，step 边界生效。

        这里只负责投递，不改 session：真正的落盘与事件由 Agent 在安全
        注入点统一处理，避免 user 消息插进 assistant tool_calls 与 tool
        结果之间，破坏工具配对。
        """
        state = self.server.projects.state(str(payload.get("project") or "") or None)
        session_id = str(payload.get("session") or "")
        text = str(payload.get("text") or "").strip()
        if not text:
            self._send_json({"error": "插话内容不能为空"}, 400)
            return
        if len(text) > 2000:
            self._send_json({"error": "插话过长（上限 2000 字）"}, 400)
            return
        entry = state.running.get(session_id)
        if not entry or entry.get("task") is None or entry.get("steer") is None:
            self._send_json({"error": "该会话没有正在运行的任务", "code": "not_running"}, 409)
            return
        loop = entry.get("loop")
        if loop is None or loop.is_closed():
            self._send_json({"error": "任务正在收尾", "code": "not_running"}, 409)
            return
        loop.call_soon_threadsafe(entry["steer"].put_nowait, text)
        self._send_json({"queued": True, "session": session_id})

    # ---------------------------------------------------------- 应用级服务库

    def _app_dir(self) -> Path:
        """应用级状态根：服务库与项目注册表都在这里。"""
        return self.server.projects.base.app_state_dir

    def _providers_payload(self) -> dict[str, Any]:
        data = read_app_settings(self._app_dir())
        return {
            "providers": [
                {
                    "id": item["id"],
                    "name": item["name"],
                    "provider": item["provider"],
                    "base_url": item["base_url"],
                    "api_key_set": bool(item["api_key"]),
                    "api_key_hint": mask_secret(item["api_key"]),
                }
                for item in data["providers"]
            ],
            "default_provider_id": data["default_provider_id"],
        }

    def _save_provider(self, payload: dict[str, Any], state: AppState) -> None:
        """新增或更新服务。api_key 留空表示保持原值（新服务可用当前项目密钥）。"""
        app_dir = self._app_dir()
        data = read_app_settings(app_dir)
        providers = data["providers"]
        pid = str(payload.get("id") or "").strip()
        name = str(payload.get("name") or "").strip()
        provider = str(payload.get("provider") or "").strip()
        base_url = str(payload.get("base_url") or "").strip().rstrip("/")
        key_raw = payload.get("api_key")
        use_current_key = bool(payload.get("use_current_key"))
        existing = next((item for item in providers if item["id"] == pid), None) if pid else None
        if existing is not None:
            if name:
                existing["name"] = name
            if provider:
                existing["provider"] = provider
            if base_url:
                existing["base_url"] = base_url
            if key_raw is not None and str(key_raw) != "":
                existing["api_key"] = str(key_raw).strip()
            elif use_current_key and not existing.get("api_key"):
                existing["api_key"] = state.config.api_key
        else:
            if not name:
                self._send_json({"error": "请填写服务名称"}, 400)
                return
            pid = pid or f"p-{uuid.uuid4().hex[:8]}"
            api_key = str(key_raw or "").strip()
            if not api_key and use_current_key:
                api_key = state.config.api_key
            providers.append({
                "id": pid,
                "name": name,
                "provider": provider or "openai",
                "base_url": base_url,
                "api_key": api_key,
            })
        try:
            write_app_settings(app_dir, {
                "version": 1,
                "providers": providers,
                "default_provider_id": data["default_provider_id"],
            })
        except OSError as exc:
            self._send_json({"error": f"写入服务库失败：{exc}"}, 500)
            return
        self._send_json({"saved": pid, **self._providers_payload()})

    def _delete_provider(self, provider_id: str) -> None:
        app_dir = self._app_dir()
        data = read_app_settings(app_dir)
        providers = data["providers"]
        deleted = next((item for item in providers if item["id"] == provider_id), None)
        remaining = [item for item in providers if item["id"] != provider_id]
        if deleted is None:
            self._send_json({"error": "服务不存在"}, 404)
            return
        default_id = data["default_provider_id"]
        if default_id == provider_id:
            default_id = remaining[0]["id"] if remaining else ""
        try:
            write_app_settings(app_dir, {
                "version": 1,
                "providers": remaining,
                "default_provider_id": default_id,
            })
        except OSError as exc:
            self._send_json({"error": f"写入服务库失败：{exc}"}, 500)
            return
        self._clear_provider_references(provider_id, deleted)
        self._send_json({"deleted": provider_id, **self._providers_payload()})

    def _clear_provider_references(
        self, provider_id: str, deleted: dict[str, Any] | None = None
    ) -> None:
        """服务被删后，清掉引用并重建受影响项目的运行时 provider。

        如果项目里保存的 base_url / api_key 就是被删服务的值，一并清掉，
        让配置回退到 .env 或默认值；否则下次聊天仍会请求已删除的服务。
        """
        manager = self.server.projects
        # 模型选择现在是应用级的：服务被删后，全局模型引用也要一起清掉，
        # 否则任何工作区重新加载配置都会把已删除的服务 id 又带回来。
        app_dir = self._app_dir()
        global_model = read_global_model_settings(app_dir)
        if str(global_model.get("provider_id") or "") == provider_id:
            global_model["provider_id"] = ""
            if deleted:
                if str(global_model.get("base_url") or "").rstrip("/") == str(
                    deleted.get("base_url") or ""
                ).rstrip("/"):
                    global_model.pop("base_url", None)
                if str(global_model.get("api_key") or "") == str(deleted.get("api_key") or ""):
                    global_model.pop("api_key", None)
            try:
                write_global_model_settings(app_dir, global_model)
            except OSError:
                pass
        for project in manager.registry.list():
            settings_path = Path(project.path) / ".zgent" / "settings.json"
            if not settings_path.exists():
                continue
            try:
                raw = json.loads(settings_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(raw, dict) or str(raw.get("provider_id") or "") != provider_id:
                continue
            raw["provider_id"] = ""
            if deleted:
                if str(raw.get("base_url") or "").rstrip("/") == str(
                    deleted.get("base_url") or ""
                ).rstrip("/"):
                    raw.pop("base_url", None)
                if str(raw.get("api_key") or "") == str(deleted.get("api_key") or ""):
                    raw.pop("api_key", None)
            try:
                settings_path.write_text(
                    json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
                )
            except OSError:
                continue
            cached = manager._states.get(project.id)
            if cached is not None:
                # 重新从磁盘派生配置，确保 base_url / api_key / provider 同步更新。
                fresh = Config.from_env(Path(project.path), manager.base.app_state_dir)
                cached.reconfigure(fresh)
        manager.reconfigure_cached()

    # ---------------------------------------------------------- 数据与日志统计

    def _data_stats(self, state: AppState) -> dict[str, Any]:
        logs = {"path": str(self._app_dir() / "logs" / "zgent.log")}
        if state.project is None:
            return {
                "sessions": {"count": 0, "bytes": 0},
                "memory": {"count": 0, "bytes": 0},
                "tasks": {"count": 0, "bytes": 0},
                "logs": logs,
            }
        state_dir = state.config.state_dir
        return {
            "sessions": _dir_stats(state_dir / "sessions"),
            "memory": _dir_stats(state_dir / "memory"),
            "tasks": _dir_stats(state_dir / "tasks"),
            "logs": logs,
        }

    def _clean_data(self, payload: dict[str, Any], state: AppState) -> None:
        """只允许清理 .zgent/ 下四个运行时目录，且 confirm 必须为 true。"""
        if payload.get("confirm") is not True:
            self._send_json({"error": "清理需要确认：请传 confirm: true"}, 400)
            return
        if state.project is None:
            self._send_json({"error": "请先选择一个工作区"}, 409)
            return
        if state.running:
            self._send_json({"error": "有任务正在运行，不能清理数据"}, 409)
            return
        targets = payload.get("targets")
        if not isinstance(targets, list) or not targets:
            self._send_json({"error": "缺少要清理的目标"}, 400)
            return
        names = [str(item).strip() for item in targets]
        unknown = [name for name in names if name not in _DATA_CLEAN_TARGETS]
        if unknown:
            self._send_json({"error": f"不允许清理：{'、'.join(unknown)}"}, 400)
            return
        state_dir = state.config.state_dir
        cleaned: dict[str, Any] = {}
        for name in names:
            target = state_dir / name
            removed = _dir_stats(target)
            if target.is_dir():
                shutil.rmtree(target)
            # 重建空目录，后续会话与任务还能继续写入。
            target.mkdir(parents=True, exist_ok=True)
            cleaned[name] = removed
        if "sessions" in names:
            # 会话文件已删，内存里的会话/计划/用量缓存也必须一起清掉，
            # 否则下一次 bootstrap 还会拿到旧会话。
            with state.lock:
                state.sessions.clear()
                state.todos.clear()
                state.usage.clear()
        self._send_json({"cleaned": names, **self._data_stats(state)})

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
                value = float(raw) if key in {"temperature", "timeout", "intent_timeout"} else int(raw)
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
            intent_timeout = number("intent_timeout", current.intent_timeout, 1, 120)
            upload_max_mb = number("upload_max_mb", current.upload_max_mb, 1, 100)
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

        default_effort = str(payload.get("default_effort") or current.default_effort).strip().lower()
        if default_effort not in EFFORT_LEVELS:
            self._send_json({"error": "未知的推理档位"}, 400)
            return
        default_permission = str(payload.get("default_permission") or current.default_permission).strip().lower()
        if default_permission not in PERMISSION_MODES:
            self._send_json({"error": "未知的权限模式"}, 400)
            return
        default_run_mode = str(payload.get("default_run_mode") or current.default_run_mode).strip().lower()
        if default_run_mode not in RUN_MODES:
            self._send_json({"error": "未知的运行模式"}, 400)
            return
        default_web = payload.get("default_web")
        if isinstance(default_web, str):
            default_web = default_web.strip().lower() in {"1", "true", "yes", "on"}
        if not isinstance(default_web, bool):
            default_web = current.default_web

        intent_panel = payload.get("intent_panel")
        if isinstance(intent_panel, str):
            intent_panel = intent_panel.strip().lower() in {"1", "true", "yes", "on"}
        if not isinstance(intent_panel, bool):
            intent_panel = current.intent_panel

        if "provider_id" in payload:
            provider_id = str(payload.get("provider_id") or "").strip()
        else:
            provider_id = current.provider_id
        if provider_id and resolve_provider(current.app_state_dir, provider_id) is None:
            self._send_json({"error": "未知的模型服务"}, 400)
            return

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
            provider_id=provider_id,
            temperature=temperature,
            max_steps=max_steps,
            max_tokens=max_tokens,
            timeout=timeout,
            context_tokens=context_tokens,
            include_usage=include_usage,
            send_reasoning_effort=send_effort,
            default_effort=default_effort,
            default_permission=default_permission,
            default_run_mode=default_run_mode,
            default_web=default_web,
            intent_panel=intent_panel,
            intent_timeout=intent_timeout,
            upload_max_mb=upload_max_mb,
            workspace=current.workspace,
            app_dir=current.app_dir,
        )
        # 选了服务时，服务库里的 base_url / api_key 立即生效。
        apply_provider_profile(config)
        # 保存前留一份上一版，避免误点预设后无法找回已调好的配置。
        try:
            previous = state.config.settings_path
            if previous.exists():
                previous.replace(previous.with_suffix(".json.bak"))
        except OSError:
            pass
        # 选了服务时，密钥只留在应用级服务库，项目 settings.json 不重复落明文。
        # 运行时仍用完整密钥构造 provider。
        runtime_key = config.api_key
        if provider_id:
            config.api_key = ""
        try:
            # 只把这次真正改动的键写回文件，避免把当前默认值固化进老项目。
            path = config.save_settings(only=set(payload) & set(config.to_settings()))
        except OSError as exc:
            config.api_key = runtime_key
            self._send_json({"error": f"写入设置失败：{exc}"}, 500)
            return
        config.api_key = runtime_key
        # 模型选择是应用级偏好：写进应用目录后，其他工作区立即跟着切。
        model_changed = bool(set(payload) & set(MODEL_SETTING_KEYS))
        if model_changed:
            global_model = {key: getattr(config, key) for key in MODEL_SETTING_KEYS}
            if config.provider_id:
                # 选了服务库条目时，密钥只留在服务库里，不重复落盘。
                global_model["api_key"] = ""
            try:
                write_global_model_settings(config.app_state_dir, global_model)
            except OSError as exc:
                self._send_json({"error": f"写入模型选择失败：{exc}"}, 500)
                return
        state.reconfigure(config)
        if model_changed:
            self.server.projects.reconfigure_cached(skip=state.project_id)
        self._send_json({**state.settings_payload(), "saved": True, "path": str(path)})

    def _test_settings(self, payload: dict[str, Any], state: AppState) -> None:
        provider = str(payload.get("provider") or "openai")
        provider_id = str(payload.get("provider_id") or "").strip()
        profile = resolve_provider(state.config.app_state_dir, provider_id) if provider_id else None
        if profile:
            provider = str(profile.get("provider") or provider)
        if provider in {"mock", "offline"}:
            self._send_json({
                "ok": True,
                "models": [],
                "count": 0,
                "latency_ms": 0,
                "message": "离线模式，无需连接模型服务",
            })
            return

        if profile:
            base_url = str(profile.get("base_url") or "").strip().rstrip("/")
        else:
            base_url = str(payload.get("base_url") or "").strip().rstrip("/")
        if not base_url.startswith(("http://", "https://")):
            self._send_json({"error": "请填写有效的 Base URL"}, 400)
            return
        if profile and profile.get("api_key"):
            api_key = str(profile["api_key"])
        else:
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
        for key in (
            "provider", "provider_id", "base_url", "model", "api_key", "temperature",
            "max_steps", "max_tokens", "timeout", "context_tokens", "include_usage",
            "send_reasoning_effort", "default_effort",
            "default_permission", "default_run_mode", "default_web",
        ):
            if key in data and data[key] is not None:
                setattr(current, key, data[key])
        # 备份里的服务可能已经被删：清掉引用，避免恢复出一个不存在的服务。
        if current.provider_id and resolve_provider(current.app_state_dir, current.provider_id) is None:
            current.provider_id = ""
        apply_provider_profile(current)
        runtime_key = current.api_key
        if current.provider_id:
            current.api_key = ""
        try:
            current.save_settings()
        except OSError as exc:
            current.api_key = runtime_key
            self._send_json({"error": f"写入设置失败：{exc}"}, 500)
            return
        current.api_key = runtime_key
        model_changed = any(key in data for key in MODEL_SETTING_KEYS)
        if model_changed:
            global_model = {key: getattr(current, key) for key in MODEL_SETTING_KEYS}
            if current.provider_id:
                global_model["api_key"] = ""
            try:
                write_global_model_settings(current.app_state_dir, global_model)
            except OSError:
                pass
        state.reconfigure(current)
        if model_changed:
            self.server.projects.reconfigure_cached(skip=state.project_id)
        self._send_json({**state.settings_payload(), "restored": True})

    def _chat(self, payload: dict[str, Any]) -> None:
        text = (payload.get("text") or "").strip()
        if not text:
            self._send_json({"error": "empty message"}, 400)
            return

        state = self.server.projects.state(str(payload.get("project") or "") or None)
        if state.project is None:
            self._send_json({"error": "请先选择一个工作区"}, 409)
            return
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

        attachments = [
            {
                "name": str(item.get("name") or ""),
                "path": str(item.get("path") or ""),
                "size": int(item.get("size") or 0),
                "kind": str(item.get("kind") or ""),
            }
            for item in (payload.get("attachments") or [])
            if isinstance(item, dict) and str(item.get("path") or "").strip()
        ][:10]
        web = payload.get("web")
        web = True if web is None else bool(web)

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
                    attachments=attachments,
                    web=web,
                )
            )
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:
            # 响应头已经发出去了，这里再抛只会让前端看到一条静默断流；
            # 把异常变成一条 error 事件，保证「为什么停了」有处可查。
            try:
                line = json.dumps(
                    {"type": "error", "data": {"message": f"{type(exc).__name__}: {exc}"}},
                    ensure_ascii=False,
                )
                self.wfile.write(f"data: {line}\n\n".encode("utf-8"))
                self.wfile.flush()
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
        attachments: list[dict[str, Any]] | None = None,
        web: bool = True,
    ) -> None:
        """事件流与审批共用一条队列：Agent 协程往队列里放事件，主协程负责写 SSE。"""
        state = state or self.server.state
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[Event | None] = asyncio.Queue()
        # 运行中插话的收件箱：HTTP 线程投递，Agent 在 step 边界取走。
        # 与事件队列分开，避免插话被当成「内核事件」写回前端。
        inbox: asyncio.Queue[str] = asyncio.Queue()
        # 只记录本次运行自己发起的审批：清理时不能碰同工作区其他会话的待审批，
        # 否则并行会话里已经显示出来的卡片会被另一次流结束悄悄作废。
        owned_approvals: set[str] = set()

        async def approver(name: str, args: dict[str, Any]) -> bool:
            approval_id = uuid.uuid4().hex[:12]
            future: asyncio.Future[bool] = loop.create_future()
            state.approvals[approval_id] = (loop, future)
            owned_approvals.add(approval_id)
            await queue.put(Event("approval_required", {
                "id": approval_id,
                "name": name,
                "arguments": json.dumps(args, ensure_ascii=False, default=str),
            }))
            try:
                approved = await asyncio.wait_for(future, timeout=APPROVAL_TIMEOUT)
                reason = "approved" if approved else "denied"
            except asyncio.TimeoutError:
                approved = False
                reason = "timeout"
            except asyncio.CancelledError:
                # 任务被停止：这次审批直接作废。取消必须继续往外抛——
                # 吞掉它会退化成本次工具「未获批准」，任务照样跑完，
                # /api/cancel 就变成了假停止。
                state.approvals.pop(approval_id, None)
                queue.put_nowait(Event("approval_resolved", {
                    "id": approval_id,
                    "name": name,
                    "approved": False,
                    "reason": "cancelled",
                }))
                raise
            finally:
                state.approvals.pop(approval_id, None)
            await queue.put(Event("approval_resolved", {
                "id": approval_id,
                "name": name,
                "approved": approved,
                "reason": reason,
            }))
            return approved

        todos = state.todos_for(session.id)
        work_root = state.work_root
        registry = build_tools(
            work_root if work_root.is_dir() else None,
            todos,
            project_dir=state.config.workspace,
        )
        provider = state.provider
        with_effort = getattr(provider, "with_effort", None)
        if callable(with_effort):
            provider = with_effort(effort)
        system_prompt = build_system_prompt(skill, str(state.work_root))
        if attachments:
            # 附件只进系统提示，不改用户消息原文：会话记录里看到的还是用户自己打的字。
            readable = [item for item in attachments if item.get("kind") in {"", "text"}]
            opaque = [item for item in attachments if item.get("kind") not in {"", "text"}]
            if readable:
                listing = "\n".join(
                    f"- {item['path']}（{item['name']}，{item['size']} 字节）" for item in readable
                )
                system_prompt += (
                    "\n\n# 本轮附件\n"
                    "用户随消息附带了下列文件，已经放进工作区，需要内容时直接用 read_file 读取：\n"
                    f"{listing}"
                )
            if opaque:
                listing = "\n".join(
                    f"- {item['path']}（{item['name']}，{item['size']} 字节）" for item in opaque
                )
                system_prompt += (
                    "\n\n# 本轮非文本附件\n"
                    "下列文件已放进工作区，但它们是图片或二进制，read_file 读不出可用的内容：\n"
                    f"{listing}\n"
                    "不要假装读过它们，也不要凭空描述其中的内容；需要里面的信息时，"
                    "明确告诉用户你无法读取，并请对方描述或换个格式。"
                )
        # 关掉联网就不把联网工具给模型，连 schema 都不给，避免它"先搜再说"。
        allowed_tools = None if web else [
            name for name in registry.names() if name not in WEB_TOOLS
        ]
        agent = Agent(
            provider=provider,
            tools=registry,
            session=session,
            system_prompt=system_prompt,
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
            allowed_tools=allowed_tools,
            # 意图面板：模型版串行执行，不与主循环抢模型通道。
            intent_analyzer=(
                LLMIntentAnalyzer(
                    provider,
                    timeout=state.config.intent_timeout,
                    health=state.intent_health,
                )
                if state.config.intent_panel
                else None
            ),
            intent_thread=state.intent_thread(session.id).get("thread", ""),
            intent_turns=int(state.intent_thread(session.id).get("turns", 0)),
            steer_inbox=inbox,
        )

        async def produce() -> None:
            try:
                async for event in agent.run(text):
                    if event.type == "usage":
                        state.record_usage(session.id, event.data)
                    elif event.type == "intent":
                        data = event.data or {}
                        reading = data.get("reading") or {}
                        # 只在模型版落定时更新主线：规则版没有跨轮视野，
                        # 拿它当主线会把主线降级成「这一句话的摘要」。
                        if data.get("status") == "ready" and reading.get("thread"):
                            state.remember_intent(session, reading)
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
            # steer 与 loop/task 同一份条目：/api/steer 从其他线程按会话找到它。
            entry.update({"loop": loop, "task": producer, "steer": inbox})
        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15.0)
                except asyncio.TimeoutError:
                    # 本地模型首字可能很慢；空注释帧让代理/WebView 不把连接当空闲掐掉，
                    # 前端只解析 data: 行，会直接忽略它。
                    try:
                        self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError):
                        break
                    continue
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
            # 只收口本次运行自己的审批；其他会话还在等待的 future 必须留着。
            for approval_id in list(owned_approvals):
                entry = state.approvals.pop(approval_id, None)
                if entry is not None and not entry[1].done():
                    entry[1].cancel()
            with state.lock:
                state.running.pop(session.id, None)


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass

    parser = argparse.ArgumentParser(prog="zgent-web", description="Zgent 浏览器界面")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址；默认只允许本机访问")
    parser.add_argument("--lan", action="store_true",
                        help="监听 0.0.0.0，让同一 Wi-Fi 下的手机/平板也能用浏览器打开（需先有本地账户）")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--provider", choices=["openai", "mock"], help="模型提供方")
    parser.add_argument("--workspace", default=str(Path.cwd()),
                        help="项目目录（Agent 直接在这里工作），默认当前目录")
    parser.add_argument("--no-open", action="store_true", help="不自动打开浏览器")
    parser.add_argument("--dev", action="store_true",
                        help="开发模式：监听 zgent/web 改动并让浏览器自动刷新（后端改动请用 python -m zgent.devrun）")
    args = parser.parse_args()
    if args.lan:
        args.host = "0.0.0.0"

    workspace = Path(args.workspace).expanduser().resolve()
    config = Config.from_env(workspace, default_app_dir())
    if args.provider:
        config.provider = args.provider

    # 非本机监听必须先有本地账户：否则同一网络里的任何人都能直接驱动机器上的 Agent。
    if not _is_loopback_host(args.host) and not LocalAccounts(config.app_state_dir).has_account():
        print("拒绝开放到局域网：还没有本地账户。", file=sys.stderr)
        print("请先在本机启动一次并完成账户注册（start-windows.bat / zgent-web），再用 --lan 或 --host 0.0.0.0 启动。",
              file=sys.stderr)
        raise SystemExit(2)

    server = ZgentServer((args.host, args.port), config, auto_add_workspace=False, dev=args.dev)
    local_host = "127.0.0.1" if args.host in {"0.0.0.0", "::", ""} else args.host
    url = f"http://{local_host}:{args.port}"
    skills = " / ".join(server.state.skills) or "无"
    print(f"Zgent Web · {url}")
    print(f"模型 {server.state.model_label} · 能力包 {skills}")
    print(f"项目目录 {server.state.work_root}")
    if not _is_loopback_host(args.host):
        addresses = dev_mode.lan_addresses()
        if addresses:
            print(f"同一 Wi-Fi 的手机/平板：http://{addresses[0]}:{args.port}")
            for ip in addresses[1:]:
                print(f"其它网卡（如 WSL/虚拟网卡，一般不用）：http://{ip}:{args.port}")
        else:
            print("未检测到局域网 IP；请用 ipconfig 查看本机 IPv4 后访问 http://<本机IP>:" + str(args.port))
        print("手机/平板打开后请用本地账户登录；切换/新建工作文件夹请在电脑上操作")
    if args.dev:
        print("开发模式：改 zgent/web 保存后浏览器自动刷新；改后端代码用 python -m zgent.devrun 自动重启")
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
