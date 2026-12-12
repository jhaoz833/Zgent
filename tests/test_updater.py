"""自动更新：版本比较、清单读取、签名校验、下载校验与安装保护。"""

from __future__ import annotations

import base64
import hashlib
import json
import sys
import threading
import zipfile
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from zgent import __version__, update_keys
from zgent.config import Config
from zgent.server import ZgentServer
from zgent.updater import UpdateError, Updater, is_newer, signature_url

TEST_KEY_ID = "test-key"
# 测试密钥在运行时生成，生产私钥永远不进仓库也不进测试。
_TEST_PRIVATE = Ed25519PrivateKey.generate()
_TEST_PUBLIC = base64.b64encode(
    _TEST_PRIVATE.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    )
).decode("ascii")


@pytest.fixture(autouse=True)
def _isolated_update_env(monkeypatch):
    monkeypatch.setattr(update_keys, "PUBLIC_KEYS", {TEST_KEY_ID: _TEST_PUBLIC})
    monkeypatch.setattr(update_keys, "ACTIVE_KEY_ID", TEST_KEY_ID)
    monkeypatch.delenv("ZGENT_UPDATE_ALLOW_UNSIGNED", raising=False)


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


def _signature_document(
    raw: bytes,
    key_id: str = TEST_KEY_ID,
    private: Ed25519PrivateKey | None = None,
) -> dict:
    private = private or _TEST_PRIVATE
    return {
        "schema": 1,
        "key_id": key_id,
        "alg": "ed25519",
        "signature": base64.b64encode(private.sign(raw)).decode("ascii"),
    }


def _write_signed(
    directory: Path,
    payload: dict,
    key_id: str = TEST_KEY_ID,
    private: Ed25519PrivateKey | None = None,
) -> Path:
    """写 latest.json，并对写盘的原始字节签名。"""
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    manifest = directory / "latest.json"
    manifest.write_bytes(raw)
    (directory / "latest.json.sig").write_text(
        json.dumps(_signature_document(raw, key_id, private), ensure_ascii=False),
        encoding="utf-8",
    )
    return manifest


def _write_manifest(
    directory: Path,
    base_url: str,
    sha256: str,
    version: str = "9.9.9",
    channel: str = "stable",
    min_version: str = "",
    key_id: str = TEST_KEY_ID,
    private: Ed25519PrivateKey | None = None,
) -> Path:
    payload = {
        "schema": 2,
        "key_id": key_id,
        "version": version,
        "url": f"{base_url}/Zgent-{version}-win-x64.zip",
        "sha256": sha256,
        "notes": "测试更新",
        "min_version": min_version,
        "channel": channel,
    }
    return _write_signed(directory, payload, key_id, private)


def test_version_compare():
    assert is_newer("0.4.1", "0.4.0")
    assert is_newer("1.0.0", "0.9.9")
    assert not is_newer("0.4.0", "0.4.0")
    assert not is_newer("0.3.9", "0.4.0")


def test_signature_url_keeps_query_string():
    assert signature_url("https://example.com/latest.json") == "https://example.com/latest.json.sig"
    assert (
        signature_url("https://example.com/dl/latest.json?token=1")
        == "https://example.com/dl/latest.json.sig?token=1"
    )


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
        assert checked["state"]["signature_verified"] is True
        assert checked["state"]["key_id"] == TEST_KEY_ID
        assert checked["state"]["verified_at"]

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
    _write_signed(served, {"version": "9.9.9", "sha256": sha, "channel": "stable"})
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


def test_tampered_manifest_is_rejected(tmp_path: Path):
    served = tmp_path / "served"
    served.mkdir()
    httpd, base = _serve(served)
    manifest = _write_manifest(served, base, "0" * 64)
    try:
        # 签名校验通过前改清单一个字节也要被拦住（这里追加空格，JSON 仍然合法）
        manifest.write_bytes(manifest.read_bytes() + b" ")
        updater = Updater(tmp_path / "app")
        updater.save_config(f"{base}/latest.json", "stable")
        result = updater.check()
        assert result["state"]["phase"] == "error"
        assert "签名校验失败" in result["state"]["message"]
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_tampered_signature_is_rejected(tmp_path: Path):
    served = tmp_path / "served"
    served.mkdir()
    httpd, base = _serve(served)
    _write_manifest(served, base, "0" * 64)
    sig_path = served / "latest.json.sig"
    document = json.loads(sig_path.read_text(encoding="utf-8"))
    document["signature"] = base64.b64encode(_TEST_PRIVATE.sign(b"other")).decode("ascii")
    sig_path.write_text(json.dumps(document), encoding="utf-8")
    try:
        updater = Updater(tmp_path / "app")
        updater.save_config(f"{base}/latest.json", "stable")
        result = updater.check()
        assert result["state"]["phase"] == "error"
        assert "签名校验失败" in result["state"]["message"]
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_unknown_key_is_rejected(tmp_path: Path):
    served = tmp_path / "served"
    served.mkdir()
    httpd, base = _serve(served)
    _write_manifest(served, base, "0" * 64, key_id="someone-else")
    try:
        updater = Updater(tmp_path / "app")
        updater.save_config(f"{base}/latest.json", "stable")
        result = updater.check()
        assert result["state"]["phase"] == "error"
        assert "未知签名密钥" in result["state"]["message"]
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_missing_signature_is_rejected(tmp_path: Path):
    served = tmp_path / "served"
    served.mkdir()
    httpd, base = _serve(served)
    (served / "latest.json").write_text(
        json.dumps({"version": "9.9.9", "sha256": "0" * 64}), encoding="utf-8"
    )
    try:
        updater = Updater(tmp_path / "app")
        updater.save_config(f"{base}/latest.json", "stable")
        result = updater.check()
        assert result["state"]["phase"] == "error"
        assert "缺少签名" in result["state"]["message"]
        assert result["state"]["signature_verified"] is False
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_no_builtin_public_key_fails_closed(tmp_path: Path, monkeypatch):
    served = tmp_path / "served"
    served.mkdir()
    httpd, base = _serve(served)
    _write_manifest(served, base, "0" * 64)
    monkeypatch.setattr(update_keys, "PUBLIC_KEYS", {})
    try:
        updater = Updater(tmp_path / "app")
        updater.save_config(f"{base}/latest.json", "stable")
        result = updater.check()
        assert result["state"]["phase"] == "error"
        assert "没有内置更新公钥" in result["state"]["message"]
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_manifest_key_id_must_match_signature(tmp_path: Path):
    served = tmp_path / "served"
    served.mkdir()
    httpd, base = _serve(served)
    _write_signed(
        served,
        {
            "schema": 2,
            "key_id": "another-key",
            "version": "9.9.9",
            "sha256": "0" * 64,
            "channel": "stable",
        },
    )
    try:
        updater = Updater(tmp_path / "app")
        updater.save_config(f"{base}/latest.json", "stable")
        result = updater.check()
        assert result["state"]["phase"] == "error"
        assert "不一致" in result["state"]["message"]
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_oversized_signature_is_rejected(tmp_path: Path):
    served = tmp_path / "served"
    served.mkdir()
    httpd, base = _serve(served)
    _write_manifest(served, base, "0" * 64)
    (served / "latest.json.sig").write_text("x" * (9 * 1024), encoding="utf-8")
    try:
        updater = Updater(tmp_path / "app")
        updater.save_config(f"{base}/latest.json", "stable")
        result = updater.check()
        assert result["state"]["phase"] == "error"
        assert "太大" in result["state"]["message"]
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_dev_flag_allows_unsigned_manifest(tmp_path: Path, monkeypatch):
    served = tmp_path / "served"
    served.mkdir()
    httpd, base = _serve(served)
    (served / "latest.json").write_text(
        json.dumps({"version": "9.9.9", "sha256": "0" * 64, "channel": "stable"}),
        encoding="utf-8",
    )
    monkeypatch.setenv("ZGENT_UPDATE_ALLOW_UNSIGNED", "1")
    try:
        updater = Updater(tmp_path / "app")
        updater.save_config(f"{base}/latest.json", "stable")
        result = updater.check()
        assert result["state"]["phase"] == "available"
        assert result["state"]["signature_verified"] is False
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_frozen_client_never_accepts_unsigned_manifest(tmp_path: Path, monkeypatch):
    served = tmp_path / "served"
    served.mkdir()
    httpd, base = _serve(served)
    (served / "latest.json").write_text(
        json.dumps({"version": "9.9.9", "sha256": "0" * 64, "channel": "stable"}),
        encoding="utf-8",
    )
    monkeypatch.setenv("ZGENT_UPDATE_ALLOW_UNSIGNED", "1")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    try:
        updater = Updater(tmp_path / "app")
        updater.save_config(f"{base}/latest.json", "stable")
        result = updater.check()
        assert result["state"]["phase"] == "error"
        assert "缺少签名" in result["state"]["message"]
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
        assert data["state"]["signature_verified"] is False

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
