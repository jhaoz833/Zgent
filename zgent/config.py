from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .secrets import protect, unprotect

SETTINGS_REL = Path(".zgent") / "settings.json"
# 模型相关键是应用级偏好：在哪个工作区切换模型，其他工作区也跟着用同一个模型。
MODEL_SETTING_KEYS = (
    "provider",
    "provider_id",
    "base_url",
    "model",
    "api_key",
    "temperature",
    "max_tokens",
    "timeout",
    "include_usage",
    "send_reasoning_effort",
)
_SETTING_KEYS = (
    "provider",
    "provider_id",
    "base_url",
    "model",
    "api_key",
    "temperature",
    "max_steps",
    "max_tokens",
    "timeout",
    "context_tokens",
    "include_usage",
    "send_reasoning_effort",
    "default_effort",
    "default_permission",
    "default_run_mode",
    "default_web",
    "intent_panel",
    "intent_timeout",
    "upload_max_mb",
)


def default_app_dir() -> Path:
    """应用级状态根：项目注册表等放这里，不随项目切换而移动。

    桌面版与 Web 版共用同一份注册表，所以从桌面加过的项目在浏览器里也看得见。
    """
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "Zgent"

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
    if key in {"temperature", "timeout", "intent_timeout"}:
        return float(value)
    if key in {"max_steps", "max_tokens", "context_tokens", "upload_max_mb"}:
        return int(value) if value is not None else None
    if key in {"include_usage", "send_reasoning_effort", "default_web", "intent_panel"}:
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in {"1", "true", "yes", "on"}
    return str(value)


def mask_secret(secret: str) -> str:
    """给 UI 展示用的脱敏摘要，不返回完整密钥。"""
    if not secret:
        return ""
    if len(secret) <= 8:
        return "*" * len(secret)
    return f"{secret[:3]}{'*' * min(12, len(secret) - 6)}{secret[-3:]}"


def app_settings_path(app_dir: Path) -> Path:
    """应用级服务库文件：所有项目共用的模型服务清单。"""
    return Path(app_dir) / "settings.json"


def read_app_settings(app_dir: Path) -> dict[str, Any]:
    """读应用级服务库；文件缺失或损坏时返回空库结构。"""
    empty: dict[str, Any] = {"version": 1, "providers": [], "default_provider_id": ""}
    path = app_settings_path(app_dir)
    if not path.exists():
        return empty
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return empty
    if not isinstance(data, dict):
        return empty
    providers: list[dict[str, Any]] = []
    for item in data.get("providers") or []:
        if not isinstance(item, dict):
            continue
        pid = str(item.get("id") or "").strip()
        if not pid:
            continue
        providers.append({
            "id": pid,
            "name": str(item.get("name") or pid),
            "provider": str(item.get("provider") or "openai"),
            "base_url": str(item.get("base_url") or ""),
            "api_key": unprotect(str(item.get("api_key") or "")),
        })
    default_id = str(data.get("default_provider_id") or "")
    if default_id and not any(item["id"] == default_id for item in providers):
        default_id = ""
    return {"version": 1, "providers": providers, "default_provider_id": default_id}


def write_app_settings(app_dir: Path, data: dict[str, Any]) -> Path:
    path = app_settings_path(app_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    providers = []
    for item in data.get("providers") or []:
        row = dict(item)
        row["api_key"] = protect(str(row.get("api_key") or ""))
        providers.append(row)
    payload = {
        "version": 1,
        "providers": providers,
        "default_provider_id": str(data.get("default_provider_id") or ""),
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def resolve_provider(app_dir: Path, provider_id: str) -> dict[str, Any] | None:
    """按 id 在服务库里找服务；找不到返回 None。"""
    if not provider_id:
        return None
    for item in read_app_settings(app_dir)["providers"]:
        if item["id"] == provider_id:
            return item
    return None


def global_model_path(app_dir: Path) -> Path:
    """应用级模型选择：切到哪个工作区都沿用同一个模型与服务。"""
    return Path(app_dir) / "model.json"


def read_global_model_settings(app_dir: Path) -> dict[str, Any]:
    """读应用级模型选择；文件缺失或损坏时返回空字典（行为与旧版一致）。"""
    path = global_model_path(app_dir)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    result = {key: data[key] for key in MODEL_SETTING_KEYS if key in data}
    if "api_key" in result:
        result["api_key"] = unprotect(str(result.get("api_key") or ""))
    return result


def write_global_model_settings(app_dir: Path, settings: dict[str, Any]) -> Path:
    """把模型选择写到应用级目录，所有工作区共用。密钥同样加密落盘。"""
    path = global_model_path(app_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {key: settings.get(key) for key in MODEL_SETTING_KEYS if key in settings}
    if "api_key" in payload:
        payload["api_key"] = protect(str(payload.get("api_key") or ""))
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return path


def apply_global_model(config: "Config") -> "Config":
    """把应用级模型选择覆盖到配置上。

    模型是全局偏好：在任一工作区切换后，其他工作区（包括还没有自己的
    settings.json 的新工作区）都沿用同一个模型与服务。
    """
    for key, value in read_global_model_settings(config.app_state_dir).items():
        if value is None:
            if key == "max_tokens":
                config.max_tokens = None
            continue
        try:
            setattr(config, key, _coerce(key, value))
        except (TypeError, ValueError):
            continue
    return config


def apply_provider_profile(config: "Config") -> "Config":
    """provider_id 非空且能在服务库里找到时，用库中条目覆盖 base_url / api_key。

    项目自己的 model 仍然优先（服务库不存 model）。
    """
    if not config.provider_id:
        return config
    profile = resolve_provider(config.app_state_dir, config.provider_id)
    if not profile:
        return config
    if profile.get("base_url"):
        config.base_url = str(profile["base_url"])
    config.api_key = str(profile.get("api_key") or "")
    return config


@dataclass
class Config:
    model: str = "local-model"
    base_url: str = "http://localhost:1234/v1"
    api_key: str = "lm-studio"
    provider: str = "openai"
    # 应用级服务库里的条目引用：非空时 base_url / api_key 以库中条目为准。
    provider_id: str = ""
    temperature: float = 0.7
    max_steps: int = 12
    max_tokens: int | None = None
    timeout: float = 300.0
    # 一次请求允许占用的上下文预算；超出后运行时自动压缩历史。
    context_tokens: int = 12000
    # 是否向模型服务显式请求 usage（部分本地服务不认这个参数，会直接 400）。
    include_usage: bool = False
    # 是否把推理档位透传给模型服务（reasoning_effort）。很多 OpenAI 兼容
    # 服务不认这个参数，所以默认关着，档位只影响 harness 侧的执行预算。
    send_reasoning_effort: bool = False
    # 项目默认档位 / 权限 / 运行模式 / 联网开关：设置页保存，前端按项目读取。
    default_effort: str = "medium"
    default_permission: str = "smart"
    default_run_mode: str = "act"
    default_web: bool = True
    # 意图面板：开启后每轮串行调一次模型做意图分析，再进主循环。
    # 关掉只出规则版读数，不多花一次调用，也不多等。
    intent_panel: bool = True
    # 意图分析的单次超时。本地大模型吐一段 JSON 可能要几秒到十几秒，
    # 这里给足；串行执行，所以这个值直接等于首字延迟的上限。
    intent_timeout: float = 15.0
    # 单个附件的大小上限（MB）。附件会整份读进内存再落盘，所以不能无限大。
    upload_max_mb: int = 25
    # 当前项目目录：Agent 直接在这里读写文件、跑命令。
    workspace: Path = field(default_factory=Path.cwd)
    # 应用级状态根：项目注册表放在这里，不随项目切换而移动。
    app_dir: Path | None = None

    @classmethod
    def from_env(cls, workspace: Path | None = None, app_dir: Path | None = None) -> "Config":
        ws = (workspace or Path.cwd()).resolve()
        app = Path(app_dir).resolve() if app_dir else (ws / ".zgent").resolve()
        _load_dotenv(ws / ".env")
        env = os.environ
        config = cls(
            model=env.get("ZGENT_MODEL", "local-model"),
            base_url=env.get("ZGENT_BASE_URL", env.get("OPENAI_BASE_URL", "http://localhost:1234/v1")),
            api_key=env.get("ZGENT_API_KEY", env.get("OPENAI_API_KEY", "lm-studio")),
            provider=env.get("ZGENT_PROVIDER", "openai"),
            temperature=float(env.get("ZGENT_TEMPERATURE", "0.7")),
            max_steps=int(env.get("ZGENT_MAX_STEPS", "12")),
            context_tokens=int(env.get("ZGENT_CONTEXT_TOKENS", "12000")),
            include_usage=str(env.get("ZGENT_INCLUDE_USAGE", "0")).strip().lower()
            in {"1", "true", "yes", "on"},
            send_reasoning_effort=str(
                env.get("ZGENT_SEND_REASONING_EFFORT", env.get("ZGENT_REASONING_EFFORT", "0"))
            ).strip().lower() in {"1", "true", "yes", "on"},
            intent_panel=str(env.get("ZGENT_INTENT_PANEL", "1")).strip().lower()
            in {"1", "true", "yes", "on"},
            intent_timeout=float(env.get("ZGENT_INTENT_TIMEOUT", "15")),
            upload_max_mb=int(env.get("ZGENT_UPLOAD_MAX_MB", "25")),
            workspace=ws,
            app_dir=app,
        )        # 设置页写入的 .zgent/settings.json 优先级高于 .env 与环境变量。
        data = cls.read_settings(ws)
        for key in _SETTING_KEYS:
            if key in data and data[key] is not None:
                try:
                    setattr(config, key, _coerce(key, data[key]))
                except (TypeError, ValueError):
                    continue
        # 应用级模型选择覆盖项目级模型字段：模型只在设置里选一次，
        # 切到其他工作区不用重选。上下文预算等其余键仍按项目各自生效。
        return apply_provider_profile(apply_global_model(config))

    def for_project(self, project_dir: Path) -> "Config":
        """派生一个指向别的项目的配置。

        项目级状态（会话 / 记忆 / 配置）都落在项目目录自己的 .zgent/ 下，
        应用级根（项目注册表）保持不变。

        目标项目还没有自己的 settings.json 时，沿用当前这套模型配置——
        这样新加一个项目不用把密钥重填一遍。
        """
        derived = Config.from_env(Path(project_dir), self.app_dir or self.app_state_dir)
        if derived.settings_path.exists():
            return derived
        derived.provider = self.provider
        derived.provider_id = self.provider_id
        derived.base_url = self.base_url
        derived.model = self.model
        derived.api_key = self.api_key
        derived.temperature = self.temperature
        derived.max_steps = self.max_steps
        derived.max_tokens = self.max_tokens
        derived.timeout = self.timeout
        derived.context_tokens = self.context_tokens
        derived.include_usage = self.include_usage
        derived.send_reasoning_effort = self.send_reasoning_effort
        derived.default_effort = self.default_effort
        derived.default_permission = self.default_permission
        derived.default_run_mode = self.default_run_mode
        derived.default_web = self.default_web
        derived.intent_panel = self.intent_panel
        derived.intent_timeout = self.intent_timeout
        derived.upload_max_mb = self.upload_max_mb
        # 新工作区没有自己的配置时，模型仍以全局选择为准；
        # 没有全局选择才沿用当前项目这套（旧行为）。
        return apply_provider_profile(apply_global_model(derived))

    @staticmethod
    def read_settings(workspace: Path | None = None) -> dict[str, Any]:
        """读项目级配置（<项目目录>/.zgent/settings.json）。"""
        path = (workspace or Path.cwd()).resolve() / SETTINGS_REL
        if not path.exists():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        if not isinstance(data, dict):
            return {}
        if "api_key" in data:
            data["api_key"] = unprotect(str(data.get("api_key") or ""))
        return data

    def to_settings(self) -> dict[str, Any]:
        return {key: getattr(self, key) for key in _SETTING_KEYS}

    def save_settings(self, only: set[str] | None = None) -> Path:
        """写项目配置。

        `only` 给出"用户这次真正改动的键"。未列出的键如果文件里已有旧值，
        就沿用旧值而不是把内存里的当前默认写进去——否则一次保存就会把当时
        所有默认值固化，后续升级默认值时这批老项目永远拿不到新值。
        """
        payload = self.to_settings()
        if only is not None:
            existing = self.read_settings(self.workspace)
            for key in list(payload):
                if key not in only and key in existing:
                    payload[key] = existing[key]
        payload["api_key"] = protect(str(payload.get("api_key") or ""))
        path = self.state_dir / "settings.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        return path

    @property
    def settings_path(self) -> Path:
        return self.state_dir / "settings.json"

    @property
    def settings_source(self) -> str:
        return "settings.json" if self.settings_path.exists() else ".env"

    @property
    def state_dir(self) -> Path:
        """项目级状态根：会话、记忆、配置与附件都在这里。"""
        return self.workspace / ".zgent"

    @property
    def app_state_dir(self) -> Path:
        """应用级状态根：项目注册表等，不随项目切换而移动。"""
        return self.app_dir or self.state_dir

    @property
    def sessions_dir(self) -> Path:
        return self.state_dir / "sessions"

    @property
    def skills_dir(self) -> Path:
        """能力包目录：工作区优先，找不到就退回随包发布的那份。

        源码运行时工作区根目录就有 skills/；pip 安装后工作区里没有，
        这时用打包进 wheel 的 zgent/_bundled/skills 兜底。
        """
        local = self.workspace / "skills"
        if local.is_dir():
            return local
        bundled = Path(__file__).resolve().parent / "_bundled" / "skills"
        if bundled.is_dir():
            return bundled
        repo = Path(__file__).resolve().parent.parent / "skills"
        return repo if repo.is_dir() else local
