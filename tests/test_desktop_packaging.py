from __future__ import annotations

import hashlib
import json
import os
import zipfile
from pathlib import Path

import build_windows
from zgent import __version__
from zgent.config import Config
from zgent.desktop import _prepare_home, _read_runtime, _selftest, _write_runtime


def test_runtime_file_roundtrip(tmp_path):
    _write_runtime(tmp_path, 8765)
    payload = _read_runtime(tmp_path)
    assert payload["port"] == 8765
    assert payload["url"] == "http://127.0.0.1:8765"
    assert payload["version"] == __version__


def test_read_runtime_tolerates_missing_or_broken_file(tmp_path):
    assert _read_runtime(tmp_path) == {}
    (tmp_path / "runtime.json").write_text("{ not json", encoding="utf-8")
    assert _read_runtime(tmp_path) == {}


def test_selftest_reports_all_checks_passing(tmp_path):
    _prepare_home(tmp_path)
    report_path = tmp_path / "report.json"
    code = _selftest(tmp_path, report_path)
    report = json.loads(report_path.read_text(encoding="utf-8"))
    checks = {check["name"]: check for check in report["checks"]}
    assert {"index", "app_css", "api_bootstrap", "skills"} <= set(checks)

    # Linux CI 没有 WebView2，只要求非 WebView 检查全部通过；
    # Windows 上仍然要求整个自检全绿。
    platform_checks = {
        name: check
        for name, check in checks.items()
        if name not in {"webview", "webview_edgechromium"}
    }
    assert all(check["ok"] for check in platform_checks.values())
    if os.name == "nt":
        assert code == 0
        assert report["ok"] is True
        assert all(check["ok"] for check in checks.values())


def test_build_script_reads_package_version():
    assert build_windows.read_version() == __version__


def test_make_zip_packages_the_dist_folder(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    app = dist / "Zgent"
    app.mkdir(parents=True)
    (app / "Zgent.exe").write_bytes(b"stub")
    (app / "inner").mkdir()
    (app / "inner" / "data.bin").write_bytes(b"data")
    monkeypatch.setattr(build_windows, "DIST", dist)

    archive = build_windows.make_zip(onefile=False, version="9.9.9")
    assert archive.name == "Zgent-9.9.9-win-x64.zip"
    with zipfile.ZipFile(archive) as handle:
        names = set(handle.namelist())
    assert "Zgent/Zgent.exe" in names
    assert "Zgent/inner/data.bin" in names


def test_write_update_manifest_contains_hash_and_size(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    dist.mkdir()
    archive = dist / "Zgent-9.9.9-win-x64.zip"
    archive.write_bytes(b"payload")
    monkeypatch.setattr(build_windows, "DIST", dist)

    manifest = build_windows.write_update_manifest(
        archive,
        "9.9.9",
        release_url="https://example.com/Zgent.zip",
        notes="测试说明",
        min_version="9.0.0",
        channel="beta",
        key_id="test-key",
    )
    data = json.loads(manifest.read_text(encoding="utf-8"))
    assert data["schema"] == 2
    assert data["key_id"] == "test-key"
    assert data["version"] == "9.9.9"
    assert data["url"] == "https://example.com/Zgent.zip"
    assert data["sha256"] == hashlib.sha256(b"payload").hexdigest()
    assert data["size"] == len(b"payload")
    assert data["notes"] == "测试说明"
    assert data["min_version"] == "9.0.0"
    assert data["channel"] == "beta"


def test_write_default_update_config(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    (dist / "Zgent").mkdir(parents=True)
    monkeypatch.setattr(build_windows, "DIST", dist)

    target = build_windows.write_default_update_config(
        False, "https://example.com/latest.json", "beta"
    )
    assert target is not None
    data = json.loads(target.read_text(encoding="utf-8"))
    assert data == {
        "manifest_url": "https://example.com/latest.json",
        "channel": "beta",
    }
    # onefile 不支持整目录替换，不写默认更新源。
    assert build_windows.write_default_update_config(
        True, "https://example.com/latest.json", "stable"
    ) is None


def test_prepare_home_copies_bundled_update_source(tmp_path, monkeypatch):
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "update.default.json").write_text(
        json.dumps({"manifest_url": "https://example.com/latest.json", "channel": "stable"}),
        encoding="utf-8",
    )
    monkeypatch.setattr("zgent.desktop._resource_root", lambda: bundle)

    home = tmp_path / "home"
    (home / ".zgent").mkdir(parents=True)
    (home / ".zgent" / "settings.json").write_text("{}", encoding="utf-8")
    _prepare_home(home)
    data = json.loads((home / "update.json").read_text(encoding="utf-8"))
    assert data["manifest_url"] == "https://example.com/latest.json"

    # 用户已有的更新配置不会被发布包覆盖。
    (home / "update.json").write_text(
        json.dumps({"manifest_url": "https://mine.example/latest.json", "channel": "beta"}),
        encoding="utf-8",
    )
    _prepare_home(home)
    data = json.loads((home / "update.json").read_text(encoding="utf-8"))
    assert data["manifest_url"] == "https://mine.example/latest.json"


def test_prepare_home_syncs_update_source_after_repo_rename(tmp_path, monkeypatch):
    """仓库改名 / 转移后，老用户手里那份 update.json 要能自动跟上。"""
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "update.default.json").write_text(
        json.dumps({"manifest_url": "https://github.com/newowner/Zgent/releases/latest/download/latest.json"}),
        encoding="utf-8",
    )
    monkeypatch.setattr("zgent.desktop._resource_root", lambda: bundle)

    home = tmp_path / "home"
    home.mkdir()
    (home / "update.json").write_text(
        json.dumps({
            "manifest_url": "https://github.com/oldowner/Zgent/releases/latest/download/latest.json",
            "channel": "beta",
        }),
        encoding="utf-8",
    )
    _prepare_home(home)
    data = json.loads((home / "update.json").read_text(encoding="utf-8"))
    assert data["manifest_url"] == "https://github.com/newowner/Zgent/releases/latest/download/latest.json"
    # 同域同步只换地址，用户选的渠道保留
    assert data["channel"] == "beta"


def test_prepare_home_keeps_empty_source_until_bundled_default(tmp_path, monkeypatch):
    """更新源是空的时候直接补上默认值，不该让用户手动填。"""
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "update.default.json").write_text(
        json.dumps({"manifest_url": "https://example.com/latest.json"}),
        encoding="utf-8",
    )
    monkeypatch.setattr("zgent.desktop._resource_root", lambda: bundle)

    home = tmp_path / "home"
    home.mkdir()
    (home / "update.json").write_text(json.dumps({"manifest_url": "", "channel": "stable"}), encoding="utf-8")
    _prepare_home(home)
    data = json.loads((home / "update.json").read_text(encoding="utf-8"))
    assert data["manifest_url"] == "https://example.com/latest.json"


def test_clean_stale_archives_removes_old_zips(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "Zgent-0.1.0-win-x64.zip").write_bytes(b"old")
    (dist / "Zgent-Web.zip").write_bytes(b"old")
    (dist / "keep.txt").write_text("keep", encoding="utf-8")
    monkeypatch.setattr(build_windows, "DIST", dist)

    removed = build_windows.clean_stale_archives()
    assert sorted(removed) == ["Zgent-0.1.0-win-x64.zip", "Zgent-Web.zip"]
    assert (dist / "keep.txt").exists()


def test_config_reads_context_settings(tmp_path, monkeypatch):
    (tmp_path / ".zgent").mkdir()
    (tmp_path / ".zgent" / "settings.json").write_text(
        json.dumps({"context_tokens": 20000, "include_usage": True}),
        encoding="utf-8",
    )
    config = Config.from_env(tmp_path)
    assert config.context_tokens == 20000
    assert config.include_usage is True
    assert config.to_settings()["context_tokens"] == 20000


def test_config_defaults(tmp_path, monkeypatch):
    monkeypatch.delenv("ZGENT_CONTEXT_TOKENS", raising=False)
    config = Config.from_env(tmp_path)
    assert config.context_tokens == 12000
    assert config.include_usage is False
