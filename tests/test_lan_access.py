"""局域网 / 手机平板访问：--lan 安全闸门、跨设备 Host/Origin、启动参数。"""

from __future__ import annotations

import http.client
import json
import os
import socket
import subprocess
import sys
import threading
from pathlib import Path

from zgent import dev, devrun
from zgent.config import Config
from zgent.server import ZgentServer

ROOT = Path(__file__).resolve().parent.parent


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _start(tmp_path: Path, host: str = "127.0.0.1") -> tuple[ZgentServer, int]:
    config = Config(workspace=tmp_path, provider="mock", app_dir=tmp_path / "app")
    server = ZgentServer((host, 0), config, auto_add_workspace=False)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, server.server_address[1]


def _request(port: int, method: str, path: str, payload: dict | None = None, headers: dict | None = None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    head = dict(headers or {})
    body = None
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        head.setdefault("Content-Type", "application/json")
    conn.request(method, path, body=body, headers=head)
    response = conn.getresponse()
    data = response.read()
    status = response.status
    hdrs = {k.lower(): v for k, v in response.getheaders()}
    conn.close()
    return status, hdrs, data


def test_lan_host_and_same_origin_allowed_when_bound_to_all_interfaces(tmp_path: Path):
    server, port = _start(tmp_path, host="0.0.0.0")
    lan_host = f"192.168.1.50:{port}"
    try:
        # 注册只允许本机回环：模拟电脑上完成首次账户创建
        status, _, body = _request(port, "POST", "/api/auth/register",
                                   {"email": "lan@example.com", "password": "lan-pass-123"},
                                   headers={"Host": f"127.0.0.1:{port}"})
        assert status == 200, body

        # 手机/平板通过局域网 IP 访问页面：Host 是局域网 IP 也允许
        status, _, body = _request(port, "GET", "/", headers={"Host": lan_host})
        assert status == 200 and "Zgent" in body.decode("utf-8")

        # 手机端用同一 Host/Origin 登录 → 通过 Origin 校验并拿到 Cookie
        status, headers, body = _request(
            port, "POST", "/api/auth/login",
            {"email": "lan@example.com", "password": "lan-pass-123"},
            headers={"Host": lan_host, "Origin": f"http://{lan_host}"},
        )
        assert status == 200, body
        cookie = headers.get("set-cookie", "").split(";")[0]
        assert cookie.startswith("zgent_session=")

        # 带 Cookie 访问业务 API 成功；不带 Cookie 仍然 401
        status, _, body = _request(port, "GET", "/api/bootstrap",
                                   headers={"Host": lan_host, "Cookie": cookie})
        assert status == 200
        assert json.loads(body)["needs_workspace"] is True
        status, _, _ = _request(port, "GET", "/api/bootstrap", headers={"Host": lan_host})
        assert status == 401

        # 跨站 Origin 依然被拒绝；局域网 Host 不能成为 CSRF 跳板
        status, _, body = _request(
            port, "POST", "/api/auth/login",
            {"email": "lan@example.com", "password": "lan-pass-123"},
            headers={"Host": lan_host, "Origin": "http://evil.example"},
        )
        assert status == 403 and json.loads(body)["code"] == "origin_rejected"
    finally:
        server.shutdown()
        server.server_close()


def test_exposing_to_lan_requires_existing_local_account(tmp_path: Path):
    env = os.environ.copy()
    env["LOCALAPPDATA"] = str(tmp_path / "localapp")
    env["PYTHONUTF8"] = "1"
    for flag in (["--lan"], ["--host", "0.0.0.0"]):
        result = subprocess.run(
            [sys.executable, "-m", "zgent.server", *flag, "--port", str(_free_port()), "--no-open"],
            cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=30,
        )
        assert result.returncode == 2, (flag, result.returncode, result.stdout, result.stderr)
        assert "本地账户" in result.stderr
        assert "拒绝" in result.stderr


def test_lan_addresses_shape():
    addresses = dev.lan_addresses()
    assert isinstance(addresses, list)
    for ip in addresses:
        assert isinstance(ip, str) and ip.count(".") == 3
        assert not ip.startswith("127.") and not ip.startswith("169.254.")
    assert len(addresses) == len(set(addresses))


def test_devrun_lan_flag_and_wiring():
    args, extra = devrun._parse(["--lan", "--port", "8800"])
    assert args.host == "0.0.0.0" and args.port == 8800 and extra == []
    cmd = devrun._build_cmd(args, extra, open_browser=True)
    joined = " ".join(cmd)
    assert "--dev" in cmd and "--host" in cmd and cmd[cmd.index("--host") + 1] == "0.0.0.0"
    assert "--port" in cmd and cmd[cmd.index("--port") + 1] == "8800"

    bat = (ROOT / "start-web-lan.bat").read_text(encoding="utf-8")
    assert "zgent.devrun --lan" in bat
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "start-web-lan.bat" in readme and "手机 / 平板" in readme
    server_src = (ROOT / "zgent" / "server.py").read_text(encoding="utf-8")
    assert "--lan" in server_src and "lan_addresses" in server_src
    # 热更新脚本只注入给本机回环客户端，手机/平板拿到的是干净 HTML
    assert "watcher is not None and self._client_is_loopback()" in server_src
