"""敏感字段落盘：Windows 用 DPAPI，其它平台保持可用。"""

from __future__ import annotations

import os
from pathlib import Path

from zgent.config import read_app_settings, write_app_settings
from zgent.secrets import protect, unprotect


def test_protect_roundtrip():
    value = protect("super-secret-key")
    assert unprotect(value) == "super-secret-key"
    if os.name == "nt":
        assert value.startswith("dpapi:v1:")
        assert "super-secret-key" not in value


def test_app_settings_do_not_store_plaintext(tmp_path: Path):
    write_app_settings(tmp_path, {
        "providers": [{
            "id": "p1",
            "name": "测试服务",
            "provider": "openai",
            "base_url": "https://example.com/v1",
            "api_key": "super-secret-key",
        }],
        "default_provider_id": "p1",
    })
    raw = (tmp_path / "settings.json").read_text(encoding="utf-8")
    if os.name == "nt":
        assert "super-secret-key" not in raw
    data = read_app_settings(tmp_path)
    assert data["providers"][0]["api_key"] == "super-secret-key"
