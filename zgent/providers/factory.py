"""统一的 Provider 构造入口。

此前 CLI、Web、任务 CLI、评测四处各自 new `OpenAICompatProvider`，
参数只要漏传一个，用户设置就会被静默忽略：任务 CLI 丢掉 timeout 与
usage/reasoning 开关，评测与 code CLI 只透传了 max_tokens。
这里收口成一处，保证同一份 Config 在任何入口行为一致。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .base import Provider
from .mock import MockProvider
from .openai_compat import OpenAICompatProvider

if TYPE_CHECKING:  # 避免 config -> providers 的循环导入
    from ..config import Config


def build_provider(config: "Config", *, max_tokens: int | None = None) -> Provider:
    """按 Config 构造模型服务；`max_tokens` 显式传入时覆盖配置值。"""
    if config.provider in {"mock", "offline"}:
        return MockProvider()
    return OpenAICompatProvider(
        config.base_url,
        config.api_key,
        config.model,
        config.temperature,
        timeout=config.timeout,
        max_tokens=config.max_tokens if max_tokens is None else max_tokens,
        include_usage=config.include_usage,
        send_reasoning_effort=config.send_reasoning_effort,
    )
