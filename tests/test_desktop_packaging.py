from __future__ import annotations

import json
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
    assert code == 0
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["ok"] is True
    names = {check["name"] for check in report["checks"]}
    assert {"index", "app_css", "api_bootstrap", "skills"} <= names
    assert all(check["ok"] for check in report["checks"])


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
