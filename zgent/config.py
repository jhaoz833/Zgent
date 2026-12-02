from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SETTINGS_REL = Path(".zgent") / "settings.json"
_SETTING_KEYS = (
    "provider",
    "base_url",
    "model",
    "api_key",
    "temperature",
    "max_steps",
    "max_tokens",
    "timeout",
)

# 常见的 OpenAI 兼容服务。Web 设置页直接渲染这些卡片，CLI 也可用它们做检查。
PROVIDER_PRESETS: list[dict[str, str]] = [
    {
        "id": "lm-studio",
        "name": "LM Studio",
        "group": "本地",
        "base_url": "http://localhost:1234/v1",
        "model": "local-model",
        "api_key": "lm-studio",
        "provider": "openai",
        "note": "本机运行，数据不出机器",
    },
    {
        "id": "ollama",
        "name": "Ollama",
        "group": "本地",
        "base_url": "http://localhost:11434/v1",
        "model": "qwen2.5:7b",
        "api_key": "ollama",
        "provider": "openai",
        "note": "需先 ollama serve 并拉取模型",
    },
    {
        "id": "deepseek",
        "name": "DeepSeek",
        "group": "云端",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
        "api_key": "",
        "provider": "openai",
        "note": "填入 DeepSeek API Key",
    },
    {
        "id": "openrouter",
        "name": "OpenRouter",
        "group": "云端",
        "base_url": "https://openrouter.ai/api/v1",
        "model": "openai/gpt-4o-mini",
        "api_key": "",
        "provider": "openai",
        "note": "一个 Key 切换多家模型",
    },
    {
        "id": "siliconflow",
        "name": "硅基流动",
        "group": "云端",
        "base_url": "https://api.siliconflow.cn/v1",
        "model": "Qwen/Qwen2.5-72B-Instruct",
        "api_key": "",
        "provider": "openai",
        "note": "国内 OpenAI 兼容接口",
    },
    {
        "id": "moonshot",
        "name": "Moonshot",
        "group": "云端",
        "base_url": "https://api.moonshot.cn/v1",
        "model": "moonshot-v1-8k",
        "api_key": "",
        "provider": "openai",
        "note": "Kimi 系列模型",
    },
    {
        "id": "custom",
        "name": "自定义",
        "group": "其他",
        "base_url": "",
        "model": "",
        "api_key": "",
        "provider": "openai",
        "note": "任意 OpenAI /chat/completions 服务",
    },
    {
        "id": "mock",
        "name": "离线自测",
        "group": "其他",
        "base_url": "",
        "model": "",
        "api_key": "",
        "provider": "mock",
        "note": "不连模型，验证内核闭环",
    },
]


def _load_dotenv(path: Path) -> None:
    """极简 .env 加载：已存在的环境变量优先。"""
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def _coerce(key: str, value: Any) -> Any:
    if key in {"temperature", "timeout"}:
        return float(value)
    if key in {"max_steps", "max_tokens"}:
        return int(value) if value is not None else None
    return str(value)


def mask_secret(secret: str) -> str:
    """给 UI 展示用的脱敏摘要，不返回完整密钥。"""
    if not secret:
        return ""
    if len(secret) <= 8:
        return "*" * len(secret)
    return f"{secret[:3]}{'*' * min(12, len(secret) - 6)}{secret[-3:]}"


@dataclass
class Config:
    model: str = "local-model"
    base_url: str = "http://localhost:1234/v1"
    api_key: str = "lm-studio"
    provider: str = "openai"
    temperature: float = 0.7
    max_steps: int = 12
    max_tokens: int | None = None
    timeout: float = 300.0
    workspace: Path = field(default_factory=Path.cwd)

    @classmethod
    def from_env(cls, workspace: Path | None = None) -> "Config":
        ws = (workspace or Path.cwd()).resolve()
        _load_dotenv(ws / ".env")
        env = os.environ
        config = cls(
            model=env.get("ZGENT_MODEL", "local-model"),
            base_url=env.get("ZGENT_BASE_URL", env.get("OPENAI_BASE_URL", "http://localhost:1234/v1")),
            api_key=env.get("ZGENT_API_KEY", env.get("OPENAI_API_KEY", "lm-studio")),
            provider=env.get("ZGENT_PROVIDER", "openai"),
            temperature=float(env.get("ZGENT_TEMPERATURE", "0.7")),
            max_steps=int(env.get("ZGENT_MAX_STEPS", "12")),
            workspace=ws,
        )
        # 设置页写入的 .zgent/settings.json 优先级高于 .env 与环境变量。
        data = cls.read_settings(ws)
        for key in _SETTING_KEYS:
            if key in data and data[key] is not None:
                try:
                    setattr(config, key, _coerce(key, data[key]))
                except (TypeError, ValueError):
                    continue
        return config

    @staticmethod
    def read_settings(workspace: Path | None = None) -> dict[str, Any]:
        path = (workspace or Path.cwd()).resolve() / SETTINGS_REL
        if not path.exists():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        return data if isinstance(data, dict) else {}

    def to_settings(self) -> dict[str, Any]:
        return {key: getattr(self, key) for key in _SETTING_KEYS}

    def save_settings(self) -> Path:
        path = self.workspace / SETTINGS_REL
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(self.to_settings(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        return path

    @property
    def settings_path(self) -> Path:
        return self.workspace / SETTINGS_REL

    @property
    def settings_source(self) -> str:
        return "settings.json" if self.settings_path.exists() else ".env"

    @property
    def state_dir(self) -> Path:
        return self.workspace / ".zgent"

    @property
    def sessions_dir(self) -> Path:
        return self.state_dir / "sessions"

    @property
    def skills_dir(self) -> Path:
        return self.workspace / "skills"
