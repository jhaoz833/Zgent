"""应用级服务库：服务 CRUD、密钥脱敏、项目引用与删除后的引用清理。"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from zgent.config import Config, mask_secret
from zgent.server import ZgentServer


def _start(tmp_path: Path) -> tuple[ZgentServer, str]:
    config = Config(workspace=tmp_path, provider="mock", app_dir=tmp_path / "app")
    server = ZgentServer(("127.0.0.1", 0), config)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def _get_json(base: str, path: str) -> tuple[int, dict]:
    with urlopen(base + path, timeout=20) as response:
        return response.status, json.loads(response.read())


def _post_json(base: str, path: str, payload: dict) -> tuple[int, dict]:
    request = Request(
        base + path,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=20) as response:
            return response.status, json.loads(response.read())
    except HTTPError as exc:
        return exc.code, json.loads(exc.read())


def _delete_json(base: str, path: str) -> tuple[int, dict]:
    request = Request(base + path, method="DELETE")
    try:
        with urlopen(request, timeout=20) as response:
            return response.status, json.loads(response.read())
    except HTTPError as exc:
        return exc.code, json.loads(exc.read())


def test_provider_crud_masks_keys(tmp_path: Path):
    server, base = _start(tmp_path)
    try:
        status, data = _post_json(base, "/api/providers", {
            "name": "LM Studio",
            "provider": "openai",
            "base_url": "http://localhost:1234/v1",
            "api_key": "super-secret-key-123",
        })
        assert status == 200
        pid = data["saved"]
        assert pid

        # 列表只给脱敏摘要，绝不回传明文密钥
        status, data = _get_json(base, "/api/providers")
        assert status == 200
        assert len(data["providers"]) == 1
        item = data["providers"][0]
        assert item["id"] == pid
        assert item["name"] == "LM Studio"
        assert item["provider"] == "openai"
        assert item["base_url"] == "http://localhost:1234/v1"
        assert item["api_key_set"] is True
        assert item["api_key_hint"] == mask_secret("super-secret-key-123")
        assert "api_key" not in item

        # 更新时 api_key 留空表示保持原值
        status, data = _post_json(base, "/api/providers", {
            "id": pid,
            "name": "LM Studio（本机）",
            "api_key": "",
        })
        assert status == 200
        status, data = _get_json(base, "/api/providers")
        item = data["providers"][0]
        assert item["name"] == "LM Studio（本机）"
        assert item["api_key_hint"] == mask_secret("super-secret-key-123")

        # 换密钥后摘要跟着变
        status, _ = _post_json(base, "/api/providers", {
            "id": pid,
            "api_key": "rotated-key-456",
        })
        assert status == 200
        status, data = _get_json(base, "/api/providers")
        assert data["providers"][0]["api_key_hint"] == mask_secret("rotated-key-456")

        # 删除后再删应报 404
        status, data = _delete_json(base, f"/api/providers/{pid}")
        assert status == 200
        assert data["deleted"] == pid
        status, data = _get_json(base, "/api/providers")
        assert data["providers"] == []

        status, _ = _delete_json(base, f"/api/providers/{pid}")
        assert status == 404

        # 新建服务缺名称应被拒绝
        status, data = _post_json(base, "/api/providers", {"base_url": "http://x.example/v1"})
        assert status == 400
        assert data["error"]
    finally:
        server.shutdown()


def test_project_uses_provider_profile(tmp_path: Path):
    server, base = _start(tmp_path)
    try:
        status, data = _post_json(base, "/api/providers", {
            "name": "公司网关",
            "provider": "openai",
            "base_url": "http://gateway.example/v1",
            "api_key": "gateway-key-789",
        })
        assert status == 200
        pid = data["saved"]

        status, data = _post_json(base, "/api/settings", {
            "provider": "openai",
            "base_url": "http://form.example/v1",
            "model": "my-model",
            "provider_id": pid,
            "api_key": "form-key-123",
        })
        assert status == 200
        # base_url / api_key 被服务库覆盖；项目自己的 model 仍然优先
        assert data["base_url"] == "http://gateway.example/v1"
        assert data["model"] == "my-model"
        assert data["provider_id"] == pid
        assert data["api_key_set"] is True
        assert data["api_key_hint"] == mask_secret("gateway-key-789")

        # 落盘的设置带着 provider_id 与库里的地址；密钥只留在应用级服务库
        saved = json.loads((tmp_path / ".zgent" / "settings.json").read_text(encoding="utf-8"))
        assert saved["provider_id"] == pid
        assert saved["base_url"] == "http://gateway.example/v1"
        assert saved.get("api_key", "") == ""

        # 重新加载配置时依旧按服务库生效
        reloaded = Config.from_env(tmp_path, tmp_path / "app")
        assert reloaded.provider_id == pid
        assert reloaded.base_url == "http://gateway.example/v1"
        assert reloaded.api_key == "gateway-key-789"

        # 未知服务被拒绝
        status, data = _post_json(base, "/api/settings", {"provider_id": "p-nonexistent"})
        assert status == 400
        assert "服务" in data["error"]
    finally:
        server.shutdown()


def test_delete_provider_clears_project_reference(tmp_path: Path):
    server, base = _start(tmp_path)
    try:
        status, data = _post_json(base, "/api/providers", {
            "name": "临时服务",
            "provider": "openai",
            "base_url": "http://temp.example/v1",
            "api_key": "temp-key",
        })
        assert status == 200
        pid = data["saved"]

        status, data = _post_json(base, "/api/settings", {
            "provider": "openai",
            "base_url": "http://temp.example/v1",
            "model": "m1",
            "provider_id": pid,
        })
        assert status == 200
        assert data["provider_id"] == pid

        # 再登记一个项目：它会继承当前配置（含 provider_id）
        other = tmp_path / "other"
        other.mkdir()
        status, added = _post_json(base, "/api/projects", {"mode": "attach", "path": str(other)})
        assert status == 200
        other_id = added["project"]["id"]
        other_settings = other / ".zgent" / "settings.json"
        assert json.loads(other_settings.read_text(encoding="utf-8")).get("provider_id") == pid

        status, data = _delete_json(base, f"/api/providers/{pid}")
        assert status == 200

        # 当前项目的引用被清空
        status, data = _get_json(base, "/api/settings")
        assert data["provider_id"] == ""
        current_saved = json.loads((tmp_path / ".zgent" / "settings.json").read_text(encoding="utf-8"))
        assert current_saved.get("provider_id") == ""

        # 第二个项目的引用同样被清空
        status, data = _get_json(base, f"/api/settings?project={other_id}")
        assert data["provider_id"] == ""
        assert json.loads(other_settings.read_text(encoding="utf-8")).get("provider_id") == ""

        # 当前运行时也必须停止使用已删除的服务，而不是只改磁盘
        current = server.projects.state()
        assert current.config.provider_id == ""
        assert current.config.base_url != "http://temp.example/v1"
        assert getattr(current.provider, "base_url", "") != "http://temp.example/v1"
    finally:
        server.shutdown()


def test_save_provider_can_reuse_current_project_key(tmp_path: Path):
    server, base = _start(tmp_path)
    try:
        status, data = _post_json(base, "/api/providers", {
            "name": "继承密钥",
            "provider": "openai",
            "base_url": "http://inherit.example/v1",
            "api_key": "",
            "use_current_key": True,
        })
        assert status == 200
        item = next(row for row in data["providers"] if row["name"] == "继承密钥")
        assert item["api_key_set"] is True
    finally:
        server.shutdown()


def test_restore_settings_keeps_provider_and_project_defaults(tmp_path: Path):
    server, base = _start(tmp_path)
    try:
        status, data = _post_json(base, "/api/providers", {
            "name": "恢复用服务",
            "provider": "openai",
            "base_url": "http://restore.example/v1",
            "api_key": "restore-key",
        })
        assert status == 200
        pid = data["saved"]

        status, _ = _post_json(base, "/api/settings", {
            "provider": "openai",
            "base_url": "http://restore.example/v1",
            "model": "restore-model",
            "provider_id": pid,
            "default_effort": "high",
            "default_run_mode": "plan",
            "default_web": False,
        })
        assert status == 200
        # 第二次保存会把上一版（带 provider/defaults）写成 .bak
        status, _ = _post_json(base, "/api/settings", {
            "provider": "openai",
            "default_effort": "low",
            "default_web": True,
        })
        assert status == 200

        status, data = _post_json(base, "/api/settings/restore", {})
        assert status == 200
        assert data["provider_id"] == pid
        assert data["base_url"] == "http://restore.example/v1"
        assert data["default_effort"] == "high"
        assert data["default_run_mode"] == "plan"
        assert data["default_web"] is False
    finally:
        server.shutdown()