"""自动更新：版本比较、清单读取、下载校验与安装保护。"""

from __future__ import annotations

import hashlib
import json
import threading
import zipfile
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from zgent import __version__
from zgent.config import Config
from zgent.server import ZgentServer
from zgent.updater import UpdateError, Updater, is_newer


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format, *args):  # noqa: A002
        return


def _serve(directory: Path):
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0),
        partial(_QuietHandler, directory=str(directory)),
    )
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def _make_zip(path: Path) -> None:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("Zgent/Zgent.exe", b"stub")
        archive.writestr("Zgent/_internal/data.bin", b"data")


def _write_manifest(
    directory: Path,
    base_url: str,
    sha256: str,
    version: str = "9.9.9",
    channel: str = "stable",
    min_version: str = "",
) -> None:
    payload = {
        "version": version,
        "url": f"{base_url}/Zgent-{version}-win-x64.zip",
        "sha256": sha256,
        "notes": "测试更新",
        "min_version": min_version,
        "channel": channel,
    }
    (directory / "latest.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )


def test_version_compare():
    assert is_newer("0.4.1", "0.4.0")
    assert is_newer("1.0.0", "0.9.9")
    assert not is_newer("0.4.0", "0.4.0")
    assert not is_newer("0.3.9", "0.4.0")


def test_config_rejects_insecure_url_and_persists(tmp_path: Path):
    app_dir = tmp_path / "app"
    updater = Updater(app_dir)
    with pytest.raises(UpdateError):
        updater.save_config("http://example.com/latest.json")
    updater.save_config("https://example.com/latest.json", "beta")

    reloaded = Updater(app_dir)
    assert reloaded.configured()
    payload = reloaded.payload()
    assert payload["config"]["manifest_url"] == "https://example.com/latest.json"
    assert payload["config"]["channel"] == "beta"


def test_check_and_download_from_local_manifest(tmp_path: Path):
    served = tmp_path / "served"
    served.mkdir()
    archive = served / "Zgent-9.9.9-win-x64.zip"
    _make_zip(archive)
    sha = hashlib.sha256(archive.read_bytes()).hexdigest()
    httpd, base = _serve(served)
    _write_manifest(served, base, sha)
    try:
        updater = Updater(tmp_path / "app")
        updater.save_config(f"{base}/latest.json", "stable")
        checked = updater.check()
        assert checked["state"]["phase"] == "available"
        assert checked["state"]["available"]["version"] == "9.9.9"

        downloaded = updater.download()
        assert downloaded["state"]["phase"] == "ready"
        staged = tmp_path / "app" / "updates" / "v9.9.9" / "staging" / "Zgent"
        assert (staged / "Zgent.exe").is_file()
        assert (staged / "_internal" / "data.bin").is_file()
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_manifest_without_url_uses_sibling_zip(tmp_path: Path):
    served = tmp_path / "served"
    served.mkdir()
    archive = served / "Zgent-9.9.9-win-x64.zip"
    _make_zip(archive)
    sha = hashlib.sha256(archive.read_bytes()).hexdigest()
    httpd, base = _serve(served)
    (served / "latest.json").write_text(
        json.dumps({"version": "9.9.9", "sha256": sha, "channel": "stable"}),
        encoding="utf-8",
    )
    try:
        updater = Updater(tmp_path / "app")
        updater.save_config(f"{base}/latest.json", "stable")
        assert updater.check()["state"]["phase"] == "available"
        downloaded = updater.download()
        assert downloaded["state"]["phase"] == "ready"
        assert (
            tmp_path / "app" / "updates" / "v9.9.9" / "staging" / "Zgent" / "Zgent.exe"
        ).is_file()
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_bad_checksum_is_rejected(tmp_path: Path):
    served = tmp_path / "served"
    served.mkdir()
    archive = served / "Zgent-9.9.9-win-x64.zip"
    _make_zip(archive)
    httpd, base = _serve(served)
    _write_manifest(served, base, "0" * 64)
    try:
        updater = Updater(tmp_path / "app")
        updater.save_config(f"{base}/latest.json", "stable")
        updater.check()
        result = updater.download()
        assert result["state"]["phase"] == "error"
        assert "校验失败" in result["state"]["message"]
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_stable_channel_ignores_beta_manifest(tmp_path: Path):
    served = tmp_path / "served"
    served.mkdir()
    archive = served / "Zgent-9.9.9-win-x64.zip"
    _make_zip(archive)
    sha = hashlib.sha256(archive.read_bytes()).hexdigest()
    httpd, base = _serve(served)
    _write_manifest(served, base, sha, channel="beta")
    try:
        updater = Updater(tmp_path / "app")
        updater.save_config(f"{base}/latest.json", "stable")
        result = updater.check()
        assert result["state"]["phase"] == "error"
        assert "测试版" in result["state"]["message"]

        updater.save_config(channel="beta")
        result = updater.check()
        assert result["state"]["phase"] == "available"
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_extract_rejects_zip_slip(tmp_path: Path):
    archive = tmp_path / "evil.zip"
    with zipfile.ZipFile(archive, "w") as handle:
        handle.writestr("../evil.txt", b"x")
    updater = Updater(tmp_path / "app")
    with pytest.raises(UpdateError):
        updater._extract(archive, tmp_path / "staging")


def test_apply_requires_packaged_desktop_build(tmp_path: Path):
    updater = Updater(tmp_path / "app")
    with pytest.raises(UpdateError, match="桌面安装版"):
        updater.apply()


def test_update_api_status_and_apply_guard(tmp_path: Path):
    config = Config(workspace=tmp_path, provider="mock", app_dir=tmp_path / "app")
    server = ZgentServer(("127.0.0.1", 0), config, auto_add_workspace=False)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        with urlopen(base + "/api/update/status", timeout=20) as response:
            data = json.loads(response.read())
        assert data["current"] == __version__
        assert data["supported"] is False

        request = Request(
            base + "/api/update/apply",
            data=b"{}",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(HTTPError) as excinfo:
            urlopen(request, timeout=20)
        assert excinfo.value.code == 400
        assert "桌面安装版" in json.loads(excinfo.value.read())["error"]
    finally:
        server.shutdown()
        server.server_close()
