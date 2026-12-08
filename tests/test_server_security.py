"""本地服务的来源校验：DNS rebinding 与跨站请求。"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from zgent.config import Config
from zgent.server import ZgentServer


def _start(tmp_path: Path) -> tuple[ZgentServer, str]:
    config = Config(workspace=tmp_path, provider="mock", app_dir=tmp_path / "app")
    server = ZgentServer(("127.0.0.1", 0), config, auto_add_workspace=False)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def _request(base: str, path: str, method: str = "GET", payload: dict | None = None, headers: dict | None = None):
    data = None
    values = dict(headers or {})
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        values.setdefault("Content-Type", "application/json")
    request = Request(base + path, data=data, headers=values, method=method)
    try:
        with urlopen(request, timeout=20) as response:
            return response.status, json.loads(response.read())
    except HTTPError as exc:
        body = exc.read()
        return exc.code, json.loads(body) if body else {}


def test_non_loopback_host_is_rejected(tmp_path: Path):
    server, base = _start(tmp_path)
    try:
        status, data = _request(base, "/api/auth/status", headers={"Host": "evil.example"})
        assert status == 403
        assert data["code"] == "host_rejected"
        # 正常回环 Host 仍然可用
        assert _request(base, "/api/auth/status")[0] == 200
    finally:
        server.shutdown()
        server.server_close()


def test_cross_site_post_is_rejected(tmp_path: Path):
    server, base = _start(tmp_path)
    try:
        status, data = _request(
            base,
            "/api/auth/register",
            method="POST",
            payload={"email": "a@example.com", "password": "secret-pass-1"},
            headers={"Origin": "https://evil.example"},
        )
        assert status == 403
        assert data["code"] == "origin_rejected"

        status, data = _request(
            base,
            "/api/auth/register",
            method="POST",
            payload={"email": "a@example.com", "password": "secret-pass-1"},
            headers={"Sec-Fetch-Site": "cross-site"},
        )
        assert status == 403

        # 同源（端口不同也算同源主机）允许注册
        status, _ = _request(
            base,
            "/api/auth/register",
            method="POST",
            payload={"email": "a@example.com", "password": "secret-pass-1"},
            headers={"Origin": "http://127.0.0.1:9999"},
        )
        assert status == 200
    finally:
        server.shutdown()
        server.server_close()
