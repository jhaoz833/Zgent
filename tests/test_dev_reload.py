"""开发模式（--dev）：源码免打包实时刷新，以及发布态默认关闭。"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from zgent import dev
from zgent.config import Config
from zgent.server import ZgentServer

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "zgent" / "web"


def _start(tmp_path: Path, dev_mode: bool = False, watch_dir: Path | None = None) -> tuple[ZgentServer, str]:
    config = Config(workspace=tmp_path, provider="mock", app_dir=tmp_path / "app")
    server = ZgentServer(
        ("127.0.0.1", 0),
        config,
        auto_add_workspace=False,
        dev=dev_mode,
        dev_watch_dir=watch_dir,
    )
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def _get(base: str, path: str):
    request = Request(base + path)
    try:
        with urlopen(request, timeout=20) as response:
            return response.status, response.headers, response.read()
    except HTTPError as exc:
        return exc.code, exc.headers, exc.read()


def _post(base: str, path: str, payload: dict):
    request = Request(
        base + path,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=20) as response:
            return response.status, response.read()
    except HTTPError as exc:
        return exc.code, exc.read()


def test_dev_routes_absent_in_release_mode(tmp_path: Path):
    server, base = _start(tmp_path)
    try:
        for route in ("/__dev/version", "/__dev/reload.js"):
            status, _, _ = _get(base, route)
            assert status == 404, route
        status, _, body = _get(base, "/")
        assert status == 200 and b"/__dev/reload.js" not in body
        status, _, body = _get(base, "/lab")
        assert status == 200 and b"/__dev/reload.js" not in body
        # 源码文件本身永远不带注入片段
        assert "/__dev/reload.js" not in (WEB / "index.html").read_text(encoding="utf-8")
    finally:
        server.shutdown()
        server.server_close()


def test_dev_injects_reload_script_and_serves_version(tmp_path: Path):
    watch = tmp_path / "watch"
    watch.mkdir()
    server, base = _start(tmp_path, dev_mode=True, watch_dir=watch)
    try:
        for route in ("/", "/lab", "/settings"):
            status, headers, body = _get(base, route)
            html = body.decode("utf-8")
            assert status == 200, route
            assert html.count('src="/__dev/reload.js"') == 1, route
            assert html.rfind('src="/__dev/reload.js"') < html.lower().rfind("</body>"), route
            assert headers.get("Cache-Control") == "no-store"

        status, headers, body = _get(base, "/__dev/reload.js")
        script = body.decode("utf-8")
        assert status == 200 and "javascript" in (headers.get("Content-Type") or "")
        assert headers.get("Cache-Control") == "no-store"
        for marker in ("__zgentDevReload", "/__dev/version", "location.reload", "DEV · 保存即刷新"):
            assert marker in script, marker

        status, headers, body = _get(base, "/__dev/version")
        assert status == 200 and headers.get("Cache-Control") == "no-store"
        data = json.loads(body)
        assert re.fullmatch(r"[0-9a-f]{10}:[0-9a-f]+", data["token"])
        assert data["token"] == server.dev.token()
    finally:
        server.shutdown()
        server.server_close()


def test_dev_token_changes_when_web_file_edited(tmp_path: Path):
    watch = tmp_path / "watch"
    watch.mkdir()
    (watch / "index.html").write_text("<html><body>v1</body></html>", encoding="utf-8")
    server, base = _start(tmp_path, dev_mode=True, watch_dir=watch)
    try:
        first = json.loads(_get(base, "/__dev/version")[2])["token"]
        boot = first.split(":", 1)[0]

        # 写一个更长的新文件，保证 mtime/size 指纹都变
        (watch / "index.html").write_text("<html><body>version two, longer</body></html>", encoding="utf-8")
        deadline = time.time() + 5
        second = first
        while time.time() < deadline:
            second = json.loads(_get(base, "/__dev/version")[2])["token"]
            if second != first:
                break
            time.sleep(0.15)
        assert second != first, "前端文件改动后 token 没有变化"
        assert second.split(":", 1)[0] == boot and second != first
        assert any(name == "index.html" for name in server.dev.changed)
    finally:
        server.shutdown()
        server.server_close()


def test_dev_watcher_direct_and_inject_helper(tmp_path: Path):
    watch = tmp_path / "web"
    watch.mkdir()
    watcher = dev.DevWatcher(watch, interval=0.05)
    assert watcher.token().endswith(":0")
    watcher.start()
    try:
        (watch / "app.css").write_text("body{color:red}", encoding="utf-8")
        deadline = time.time() + 3
        while time.time() < deadline and watcher.token().endswith(":0"):
            time.sleep(0.05)
        assert watcher.token().endswith(":1")
        assert watcher.changed == ["app.css"]
        # 内容不变不递增
        time.sleep(0.2)
        assert watcher.token().endswith(":1")
    finally:
        watcher.stop()

    html = "<html><body><p>hi</p></body></html>"
    injected = watcher.inject(html)
    assert injected.count('src="/__dev/reload.js"') == 1
    assert injected.rstrip().endswith("</body></html>")
    assert watcher.inject(injected) == injected  # 幂等
    no_body = watcher.inject("<div>fragment</div>")
    assert no_body.startswith("<div>fragment</div>") and 'src="/__dev/reload.js"' in no_body


def test_dev_endpoints_need_no_login_but_api_still_does(tmp_path: Path):
    server, base = _start(tmp_path, dev_mode=True, watch_dir=tmp_path)
    try:
        status, _ = _post(base, "/api/auth/register", {"email": "dev@example.com", "password": "dev-pass-123"})
        assert status == 200
        # 有账户后业务 API 没 Cookie 必须 401，但开发端点仍可读（否则热更新脚本拿不到版本）
        status, _, _ = _get(base, "/api/settings")
        assert status == 401
        status, _, body = _get(base, "/__dev/version")
        assert status == 200 and json.loads(body)["token"]
        status, _, _ = _get(base, "/__dev/reload.js")
        assert status == 200
    finally:
        server.shutdown()
        server.server_close()


def test_dev_launcher_and_ui_wiring():
    assert (ROOT / "start-web-dev.bat").is_file()
    bat = (ROOT / "start-web-dev.bat").read_text(encoding="utf-8")
    assert "zgent.devrun" in bat
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'zgent-dev = "zgent.devrun:main"' in pyproject
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "python -m zgent.devrun" in readme and "--dev" in readme
    devrun = (ROOT / "zgent" / "devrun.py").read_text(encoding="utf-8")
    for marker in ('"--dev"', '"--no-open"', "zgent.server", "SKILL.md"):
        assert marker in devrun, marker
    server = (ROOT / "zgent" / "server.py").read_text(encoding="utf-8")
    for marker in ('"/__dev/version"', '"/__dev/reload.js"', '"--dev"', "dev_mode.DevWatcher"):
        assert marker in server, marker
    # 热更新端点不能被 Service Worker 的缓存优先策略拦住（否则轮询永远读到旧 token）
    sw = (ROOT / "zgent" / "web" / "sw.js").read_text(encoding="utf-8")
    assert 'url.pathname.startsWith("/__dev/")' in sw
    assert sw.index('url.pathname.startsWith("/__dev/")') < sw.index("event.respondWith")


@pytest.mark.skipif(shutil.which("node") is None, reason="没装 node，跳过 JS 语法检查")
def test_dev_reload_script_parses(tmp_path: Path):
    target = tmp_path / "reload.js"
    target.write_text(dev.RELOAD_JS, encoding="utf-8")
    result = subprocess.run(["node", "--check", str(target)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
