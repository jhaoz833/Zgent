"""统一 Provider 构造的回归测试。

此前任务 CLI 与评测入口直接 new `OpenAICompatProvider`，只传了
base_url/key/model/temperature，导致 Config 里的 timeout、include_usage、
send_reasoning_effort 被静默丢弃。统一到 build_provider 后，任何入口都应
带上这些设置。
"""

from __future__ import annotations

from zgent.config import Config
from zgent.providers import MockProvider, OpenAICompatProvider, build_provider


def _config(**overrides) -> Config:
    data = {
        "model": "qwen3-14b",
        "base_url": "http://127.0.0.1:1234/v1/",
        "api_key": "sk-test",
        "temperature": 0.2,
        "timeout": 90.0,
        "max_tokens": 777,
        "include_usage": True,
        "send_reasoning_effort": True,
    }
    data.update(overrides)
    return Config(**data)


def test_build_provider_propagates_all_config_fields():
    provider = build_provider(_config())

    assert isinstance(provider, OpenAICompatProvider)
    assert provider.base_url == "http://127.0.0.1:1234/v1"
    assert provider.model == "qwen3-14b"
    assert provider.api_key == "sk-test"
    assert provider.temperature == 0.2
    assert provider.timeout == 90.0
    assert provider.max_tokens == 777
    assert provider.include_usage is True
    assert provider.send_reasoning_effort is True


def test_explicit_max_tokens_overrides_config():
    provider = build_provider(_config(), max_tokens=1024)
    assert provider.max_tokens == 1024


def test_none_max_tokens_falls_back_to_config():
    provider = build_provider(_config(max_tokens=None))
    assert provider.max_tokens is None


def test_mock_provider_short_circuits():
    assert isinstance(build_provider(_config(provider="mock")), MockProvider)
    assert isinstance(build_provider(_config(provider="offline")), MockProvider)
