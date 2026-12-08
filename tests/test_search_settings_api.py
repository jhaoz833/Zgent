"""搜索设置 API：读写搜索源与代理。"""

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


def _request(base: str, path: str, method: str = "GET", payload: dict | None = None):
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = Request(base + path, data=data, headers=headers, method=method)
    try:
        with urlopen(request, timeout=20) as response:
            return response.status, json.loads(response.read())
    except HTTPError as exc:
        return exc.code, json.loads(exc.read())


def test_search_settings_api(tmp_path: Path):
    server, base = _start(tmp_path)
    try:
        status, data = _request(base, "/api/search/settings")
        assert status == 200
        assert data["providers"] == []
        assert data["available"] == ["baidu", "bing", "duckduckgo"]

        status, data = _request(
            base,
            "/api/search/settings",
            method="POST",
            payload={"providers": ["baidu", "bing"], "proxy": "http://127.0.0.1:7890"},
        )
        assert status == 200
        assert data["providers"] == ["baidu", "bing"]
        assert data["proxy"] == "http://127.0.0.1:7890"

        status, data = _request(base, "/api/search/settings")
        assert data["providers"] == ["baidu", "bing"]

        status, data = _request(
            base,
            "/api/search/settings",
            method="POST",
            payload={"providers": ["nope"], "proxy": ""},
        )
        assert status == 400
        assert "未知搜索源" in data["error"]
    finally:
        server.shutdown()
        server.server_close()
