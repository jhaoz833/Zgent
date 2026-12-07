"""项目默认档位 / 权限 / 运行模式 / 联网开关进入 Config 的行为约定。"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from zgent.config import Config
from zgent.server import ZgentServer


def test_project_defaults_survive_settings_roundtrip(tmp_path: Path):
    config = Config(workspace=tmp_path, provider="mock")
    config.default_effort = "high"
    config.default_run_mode = "plan"
    config.default_web = False

    # to_settings 自动包含四个默认字段
    settings = config.to_settings()
    assert settings["default_effort"] == "high"
    assert settings["default_run_mode"] == "plan"
    assert settings["default_web"] is False
    assert settings["default_permission"] == "smart"

    config.save_settings()
    reloaded = Config.from_env(tmp_path, config.app_state_dir)
    assert reloaded.default_effort == "high"
    assert reloaded.default_run_mode == "plan"
    assert reloaded.default_web is False
    assert reloaded.default_permission == "smart"


def test_for_project_inherits_defaults_when_target_has_none(tmp_path: Path):
    base = Config(workspace=tmp_path, provider="mock")
    base.default_effort = "high"
    base.default_permission = "auto"
    base.default_run_mode = "plan"
    base.default_web = False

    other = tmp_path / "other"
    other.mkdir()
    derived = base.for_project(other)
    assert derived.default_effort == "high"
    assert derived.default_permission == "auto"
    assert derived.default_run_mode == "plan"
    assert derived.default_web is False

    # 目标项目自带 settings.json 时，以自己的文件为准
    (other / ".zgent").mkdir()
    (other / ".zgent" / "settings.json").write_text(
        json.dumps({"default_effort": "low", "default_web": True}), encoding="utf-8"
    )
    own = base.for_project(other)
    assert own.default_effort == "low"
    assert own.default_web is True
    # 文件里没写的字段用 dataclass 默认值
    assert own.default_permission == "smart"
    assert own.default_run_mode == "act"


def test_old_settings_file_without_defaults_uses_fallbacks(tmp_path: Path):
    settings = tmp_path / ".zgent" / "settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text(
        json.dumps({"provider": "mock", "model": "old-model"}), encoding="utf-8"
    )

    config = Config.from_env(tmp_path)
    assert config.provider == "mock"
    assert config.model == "old-model"
    # 旧文件没有新字段：用默认值，不报错
    assert config.default_effort == "medium"
    assert config.default_permission == "smart"
    assert config.default_run_mode == "act"
    assert config.default_web is True


# --------------------------------------------------------------------- API


def _start(tmp_path: Path) -> tuple[ZgentServer, str]:
    config = Config(workspace=tmp_path, provider="mock")
    server = ZgentServer(("127.0.0.1", 0), config)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def _get_json(base: str, path: str) -> dict:
    with urlopen(base + path, timeout=20) as response:
        return json.loads(response.read())


def _post_json(base: str, path: str, payload: dict) -> dict:
    request = Request(
        base + path,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=20) as response:
        return json.loads(response.read())


def test_api_settings_persist_project_defaults(tmp_path: Path):
    server, base = _start(tmp_path)
    try:
        saved = _post_json(base, "/api/settings", {
            "provider": "mock",
            "default_effort": "high",
            "default_permission": "auto",
            "default_run_mode": "plan",
            "default_web": False,
        })
        assert saved["saved"] is True
        assert saved["default_effort"] == "high"
        assert saved["default_permission"] == "auto"
        assert saved["default_run_mode"] == "plan"
        assert saved["default_web"] is False
        # 设置页带着当前项目信息
        assert saved["project"]["id"]

        listing = _get_json(base, "/api/settings")
        assert listing["default_effort"] == "high"
        assert listing["default_web"] is False

        data = json.loads((tmp_path / ".zgent" / "settings.json").read_text(encoding="utf-8"))
        assert data["default_effort"] == "high"
        assert data["default_run_mode"] == "plan"
        assert data["default_web"] is False
    finally:
        server.shutdown()
        server.server_close()


def test_api_settings_reject_invalid_default_effort(tmp_path: Path):
    server, base = _start(tmp_path)
    try:
        request = Request(
            base + "/api/settings",
            data=json.dumps({"provider": "mock", "default_effort": "ultra"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(HTTPError) as excinfo:
            urlopen(request, timeout=20)
        assert excinfo.value.code == 400
        assert "档位" in json.loads(excinfo.value.read())["error"]
    finally:
        server.shutdown()
        server.server_close()


def test_modes_endpoint_uses_project_defaults(tmp_path: Path):
    server, base = _start(tmp_path)
    try:
        modes = _get_json(base, "/api/modes")
        # 选项列表保持不变
        assert [row["value"] for row in modes["efforts"]] == ["low", "medium", "high", "xhigh", "max"]
        assert modes["defaults"]["effort"] == "medium"

        _post_json(base, "/api/settings", {
            "provider": "mock",
            "default_effort": "high",
            "default_permission": "auto",
            "default_run_mode": "plan",
            "default_web": False,
        })
        modes = _get_json(base, "/api/modes")
        assert modes["defaults"] == {
            "effort": "high",
            "permission": "auto",
            "run_mode": "plan",
            "web": False,
        }
    finally:
        server.shutdown()
        server.server_close()


def test_bootstrap_contains_defaults(tmp_path: Path):
    server, base = _start(tmp_path)
    try:
        data = _get_json(base, "/api/bootstrap")
        assert data["defaults"] == {
            "effort": "medium",
            "permission": "smart",
            "run_mode": "act",
            "web": True,
        }
        # 改了项目默认值之后，bootstrap 跟着变
        _post_json(base, "/api/settings", {
            "provider": "mock", "default_effort": "low", "default_web": False,
        })
        data = _get_json(base, "/api/bootstrap")
        assert data["defaults"]["effort"] == "low"
        assert data["defaults"]["web"] is False
    finally:
        server.shutdown()
        server.server_close()
