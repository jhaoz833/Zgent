"""本地账户：注册、登录、会话门禁、改密与重置。"""

from __future__ import annotations

import json
import threading
from http.cookiejar import CookieJar
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener

from zgent.config import Config
from zgent.server import ZgentServer


def _start(tmp_path: Path) -> tuple[ZgentServer, str]:
    config = Config(workspace=tmp_path, provider="mock", app_dir=tmp_path / "app")
    server = ZgentServer(("127.0.0.1", 0), config, auto_add_workspace=False)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def _client(base: str):
    jar = CookieJar()
    return build_opener(HTTPCookieProcessor(jar)), jar


def _request(opener, method: str, url: str, payload: dict | None = None):
    data = None
    headers: dict[str, str] = {}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = Request(url, data=data, headers=headers, method=method)
    try:
        with opener.open(request, timeout=20) as response:
            return response.status, json.loads(response.read())
    except HTTPError as exc:
        body = exc.read()
        return exc.code, json.loads(body) if body else {}


def _post(opener, base: str, path: str, payload: dict):
    return _request(opener, "POST", base + path, payload)


def _register(opener, base: str, email: str = "owner@example.com"):
    return _post(opener, base, "/api/auth/register", {
        "email": email,
        "password": "secret-pass-1",
    })


def test_setup_mode_register_and_session_gate(tmp_path: Path):
    server, base = _start(tmp_path)
    try:
        client, jar = _client(base)
        status, data = _request(client, "GET", base + "/api/auth/status")
        assert status == 200
        assert data["mode"] == "setup"
        assert data["authenticated"] is False

        # 还没有账户时保持开放：首次设置界面需要读取基础数据。
        status, bootstrap = _request(client, "GET", base + "/api/bootstrap")
        assert status == 200
        assert bootstrap["model_configured"] is False

        # 首次引导的第二步靠这个标记判断模型是否配置过。
        (tmp_path / "app").mkdir(exist_ok=True)
        (tmp_path / "app" / "model.json").write_text("{}", encoding="utf-8")
        status, settings = _request(client, "GET", base + "/api/settings")
        assert status == 200
        assert settings["model_configured"] is True

        status, data = _register(client, base, "Owner@Example.com")
        assert status == 200
        assert data["account"]["email"] == "owner@example.com"
        assert len(jar) == 1

        status, data = _request(client, "GET", base + "/api/auth/status")
        assert status == 200
        assert data["mode"] == "ready"
        assert data["authenticated"] is True

        # 注册后业务 API 必须带会话；新客户端没有 Cookie。
        outsider, _ = _client(base)
        for path in ("/api/bootstrap", "/api/settings", "/api/projects"):
            status, data = _request(outsider, "GET", base + path)
            assert status == 401, path
            assert data["code"] == "unauthorized"

        status, _ = _request(client, "GET", base + "/api/bootstrap")
        assert status == 200

        # 已有账户时不能重复注册。
        status, data = _register(client, base, "other@example.com")
        assert status == 409
        assert data["code"] == "exists"
    finally:
        server.shutdown()
        server.server_close()


def test_login_logout_and_rate_limit(tmp_path: Path):
    server, base = _start(tmp_path)
    try:
        owner, _ = _client(base)
        assert _register(owner, base)[0] == 200
        assert _post(owner, base, "/api/auth/logout", {})[0] == 200

        status, data = _request(owner, "GET", base + "/api/auth/status")
        assert status == 200
        assert data["mode"] == "login"
        assert data["authenticated"] is False

        status, data = _post(owner, base, "/api/auth/login", {
            "email": "owner@example.com", "password": "wrong-pass",
        })
        assert status == 401
        assert data["code"] == "invalid_credentials"

        status, data = _post(owner, base, "/api/auth/login", {
            "email": "owner@example.com", "password": "secret-pass-1",
        })
        assert status == 200
        assert data["account"]["email"] == "owner@example.com"
        assert _request(owner, "GET", base + "/api/bootstrap")[0] == 200

        assert _post(owner, base, "/api/auth/logout", {})[0] == 200
        assert _request(owner, "GET", base + "/api/bootstrap")[0] == 401
    finally:
        server.shutdown()
        server.server_close()


def test_change_password_invalidates_other_sessions(tmp_path: Path):
    server, base = _start(tmp_path)
    try:
        owner, _ = _client(base)
        assert _register(owner, base)[0] == 200
        second, _ = _client(base)
        assert _post(second, base, "/api/auth/login", {
            "email": "owner@example.com", "password": "secret-pass-1",
        })[0] == 200
        assert _request(second, "GET", base + "/api/bootstrap")[0] == 200

        status, data = _post(owner, base, "/api/auth/password", {
            "current": "wrong-pass", "next": "next-pass-2",
        })
        assert status == 400
        assert data["code"] == "invalid_password"

        status, data = _post(owner, base, "/api/auth/password", {
            "current": "secret-pass-1", "next": "next-pass-2",
        })
        assert status == 200
        assert data["account"]["email"] == "owner@example.com"

        # 另一台设备的会话被全部踢掉，当前会话保留。
        assert _request(second, "GET", base + "/api/bootstrap")[0] == 401
        assert _request(owner, "GET", base + "/api/bootstrap")[0] == 200

        assert _post(owner, base, "/api/auth/logout", {})[0] == 200
        assert _post(owner, base, "/api/auth/login", {
            "email": "owner@example.com", "password": "secret-pass-1",
        })[0] == 401
        assert _post(owner, base, "/api/auth/login", {
            "email": "owner@example.com", "password": "next-pass-2",
        })[0] == 200
    finally:
        server.shutdown()
        server.server_close()


def test_validation_and_reset(tmp_path: Path):
    server, base = _start(tmp_path)
    try:
        client, _ = _client(base)
        status, data = _post(client, base, "/api/auth/register", {
            "email": "not-an-email", "password": "secret-pass-1",
        })
        assert status == 400
        assert data["code"] == "invalid_email"

        status, data = _post(client, base, "/api/auth/register", {
            "email": "owner@example.com", "password": "short",
        })
        assert status == 400
        assert data["code"] == "weak_password"

        assert _register(client, base)[0] == 200

        status, data = _post(client, base, "/api/auth/reset", {})
        assert status == 400
        assert data["code"] == "confirm_required"

        status, _ = _post(client, base, "/api/auth/reset", {"confirm": "reset"})
        assert status == 200

        status, data = _request(client, "GET", base + "/api/auth/status")
        assert data["mode"] == "setup"
        # 重置后回到首次设置状态，业务 API 重新开放。
        assert _request(client, "GET", base + "/api/bootstrap")[0] == 200
    finally:
        server.shutdown()
        server.server_close()
