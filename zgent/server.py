from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx

from .config import PROVIDER_PRESETS, Config, mask_secret
from .eval.web import list_runs, run_detail
from .loop import Agent, build_system_prompt
from .memory.session import Session, list_sessions
from .providers import MockProvider, OpenAICompatProvider
from .skills import load_skills
from .tools.builtin import build_tools

WEB_DIR = Path(__file__).parent / "web"
INDEX_FILE = WEB_DIR / "index.html"
DASHBOARD_FILE = WEB_DIR / "dashboard.html"
THEME_CSS = WEB_DIR / "theme.css"
DASHBOARD_CSS = WEB_DIR / "dashboard.css"
DASHBOARD_JS = WEB_DIR / "dashboard.js"
SETTINGS_FILE = WEB_DIR / "settings.html"
SETTINGS_CSS = WEB_DIR / "settings.css"
SETTINGS_JS = WEB_DIR / "settings.js"
KERNEL_FILE = WEB_DIR / "kernel.html"
KERNEL_CSS = WEB_DIR / "kernel.css"
MANIFEST_FILE = WEB_DIR / "manifest.webmanifest"
SERVICE_WORKER = WEB_DIR / "sw.js"
ICON_SVG = WEB_DIR / "icon.svg"
ICON_192 = WEB_DIR / "icon-192.png"
ICON_512 = WEB_DIR / "icon-512.png"


def make_provider(config: Config):
    if config.provider in {"mock", "offline"}:
        return MockProvider()
    return OpenAICompatProvider(
        config.base_url,
        config.api_key,
        config.model,
        config.temperature,
        timeout=config.timeout,
    )


class AppState:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.skills = load_skills(config.skills_dir)
        self.tools = build_tools()
        self.provider = make_provider(config)
        self.sessions: dict[str, Session] = {}
        self.lock = threading.Lock()

    def reconfigure(self, config: Config) -> None:
        """运行时换模型：会话与工具保留，只替换 provider 和参数。"""
        with self.lock:
            self.config = config
            self.provider = make_provider(config)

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

    @property
    def runs_root(self) -> Path:
        return self.config.state_dir / "eval" / "runs"


class ZgentServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int], config: Config) -> None:
        super().__init__(address, Handler)
        self.state = AppState(config)

    def bootstrap(self, session_id: str | None = None) -> dict[str, Any]:
        # 优先恢复页面记住的会话；其次接着上次聊过的会话，避免刷新就丢上下文。
        session = self.state.load_session(session_id) if session_id else None
        if session is None:
            with self.state.lock:
                session = self.state.sessions.get("main")
            if session is None:
                latest = Session.latest(self.state.config.sessions_dir)
                session = self.state.load_session(latest.id) if latest else None
            if session is None:
                session = self.state.session(None)
        history = [
            {"role": message.role, "content": message.content}
            for message in session.messages
            if message.role in {"user", "assistant"} and message.content.strip()
        ]
        return {
            "model": self.state.model_label,
            "workspace": str(self.state.config.workspace),
            "session": session.id,
            "messages": history,
            "skills": [
                {"name": skill.name, "description": skill.description}
                for skill in self.state.skills.values()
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
        if route in {"/", "/index.html"}:
            self._send_file(INDEX_FILE)
        elif route in {"/eval", "/eval/"}:
            self._send_file(DASHBOARD_FILE)
        elif route == "/theme.css":
            self._send_file(THEME_CSS)
        elif route == "/dashboard.css":
            self._send_file(DASHBOARD_CSS)
        elif route == "/dashboard.js":
            self._send_file(DASHBOARD_JS)
        elif route in {"/kernel", "/kernel/"}:
            self._send_file(KERNEL_FILE)
        elif route == "/kernel.css":
            self._send_file(KERNEL_CSS)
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
            self._send_json(self.server.state.settings_payload())
        elif route == "/api/bootstrap":
            params = parse_qs(query)
            requested = (params.get("session") or [None])[0]
            self._send_json(self.server.bootstrap(requested))
        elif route == "/api/sessions":
            self._send_json({"sessions": list_sessions(self.server.state.config.sessions_dir)})
        elif route.startswith("/api/sessions/"):
            session_id = route.removeprefix("/api/sessions/")
            session = self.server.state.load_session(session_id)
            if session is None:
                self._send_json({"error": "会话不存在"}, 404)
            else:
                self._send_json({
                    "session": session.id,
                    "messages": [
                        {"role": message.role, "content": message.content}
                        for message in session.messages
                        if message.role in {"user", "assistant"} and message.content.strip()
                    ],
                })
        elif route == "/api/eval/runs":
            self._send_json(list_runs(self.server.state.runs_root))
        elif route.startswith("/api/eval/runs/"):
            run_id = route.removeprefix("/api/eval/runs/")
            detail = run_detail(self.server.state.runs_root, run_id)
            if detail is None:
                self._send_json({"error": "run not found"}, 404)
            else:
                self._send_json(detail)
        else:
            self._send_json({"error": "not found"}, 404)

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

        if route == "/api/session":
            session = self.server.state.create_session()
            self._send_json({"session": session.id})
        elif (match := re.fullmatch(r"/api/sessions/([^/]+)/(title|delete)", route)):
            session_id, action = match.group(1), match.group(2)
            if action == "title":
                title = str(payload.get("title") or "").strip()
                if not self.server.state.rename_session(session_id, title):
                    self._send_json({"error": "会话不存在"}, 404)
                else:
                    self._send_json({"session": session_id, "title": " ".join(title.split())[:60]})
            elif not self.server.state.delete_session(session_id):
                self._send_json({"error": "会话不存在"}, 404)
            else:
                self._send_json({"deleted": session_id})
        elif route == "/api/chat":
            self._chat(payload)
        elif route == "/api/settings":
            self._save_settings(payload)
        elif route == "/api/settings/test":
            self._test_settings(payload)
        elif route == "/api/settings/reset":
            self._reset_settings()
        elif route == "/api/settings/restore":
            self._restore_settings()
        else:
            self._send_json({"error": "not found"}, 404)

    def _save_settings(self, payload: dict[str, Any]) -> None:
        state = self.server.state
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
        except ValueError as exc:
            self._send_json({"error": str(exc)}, 400)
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
            temperature=temperature,
            max_steps=max_steps,
            max_tokens=max_tokens,
            timeout=timeout,
            workspace=current.workspace,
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

    def _test_settings(self, payload: dict[str, Any]) -> None:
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
        api_key = str(key_raw).strip() if key_raw else self.server.state.config.api_key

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

    def _reset_settings(self) -> None:
        state = self.server.state
        path = state.config.settings_path
        if path.exists():
            try:
                path.unlink()
            except OSError as exc:
                self._send_json({"error": f"删除设置失败：{exc}"}, 500)
                return
        config = Config.from_env(state.config.workspace)
        state.reconfigure(config)
        self._send_json({**state.settings_payload(), "reset": True})

    def _restore_settings(self) -> None:
        """把上一版 settings.json.bak 恢复回来。"""
        state = self.server.state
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
                    "max_steps", "max_tokens", "timeout"):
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

        state = self.server.state
        session = state.session(payload.get("session"))
        skill = state.skills.get(payload.get("skill") or "")
        agent = Agent(
            provider=state.provider,
            tools=state.tools,
            session=session,
            system_prompt=build_system_prompt(skill, str(state.config.workspace)),
            max_steps=state.config.max_steps,
            skill_name=skill.name if skill else None,
        )

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()

        try:
            asyncio.run(self._pump(agent, text))
        except (BrokenPipeError, ConnectionResetError):
            pass

    async def _pump(self, agent: Agent, text: str) -> None:
        async for event in agent.run(text):
            line = f"data: {json.dumps(event.to_dict(), ensure_ascii=False)}\n\n"
            try:
                self.wfile.write(line.encode("utf-8"))
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                break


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
    config = Config.from_env(workspace)
    if args.provider:
        config.provider = args.provider

    server = ZgentServer((args.host, args.port), config)
    url = f"http://{args.host}:{args.port}"
    skills = " / ".join(server.state.skills) or "无"
    print(f"Zgent Web · {url}")
    print(f"模型 {server.state.model_label} · 体验包 {skills}")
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
