from __future__ import annotations

import asyncio
import copy
import json
from typing import Any, AsyncIterator

import httpx

from ..modes import effort_reasoning
from ..types import Message, ToolCall
from .base import Chunk, ProviderError

_RETRYABLE_MARKERS = (
    "HTTP 429",
    "HTTP 500",
    "HTTP 502",
    "HTTP 503",
    "HTTP 504",
    "连接模型服务失败",
)


def _retryable(message: str) -> bool:
    return any(marker in message for marker in _RETRYABLE_MARKERS)


def _sanitize_tool_calls(calls: dict[int, dict[str, str]]) -> list[ToolCall]:
    """模型可能给出空串、非法 JSON、数组等参数；统一收敛成合法对象。

    这一步专门防 LM Studio 之类服务在空参数上直接 500。
    """
    cleaned: list[ToolCall] = []
    for index, slot in sorted(calls.items()):
        name = (slot.get("name") or "").strip()
        if not name:
            continue
        raw = (slot.get("arguments") or "").strip()
        try:
            parsed = json.loads(raw) if raw else {}
            if not isinstance(parsed, dict):
                parsed = {}
        except json.JSONDecodeError:
            parsed = {}
        cleaned.append(
            ToolCall(
                id=slot.get("id") or f"call_{index}",
                name=name,
                arguments=json.dumps(parsed, ensure_ascii=False),
            )
        )
    return cleaned


def _normalize_usage(raw: Any) -> dict[str, int]:
    """把各家服务五花八门的 usage 字段收敛成统一的三个数字。"""
    if not isinstance(raw, dict):
        return {}
    usage: dict[str, int] = {}
    for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
        value = raw.get(key)
        if isinstance(value, bool):
            continue
        if isinstance(value, (int, float)):
            usage[key] = int(value)
    if not usage:
        return {}
    if "total_tokens" not in usage:
        usage["total_tokens"] = usage.get("prompt_tokens", 0) + usage.get("completion_tokens", 0)
    return usage


class OpenAICompatProvider:
    """任何兼容 OpenAI /chat/completions 的服务：

    LM Studio、Ollama、DeepSeek、OpenRouter、硅基流动、vLLM……
    换服务只需要改 base_url / model / api_key，内核不动。
    """

    name = "openai-compat"

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        temperature: float = 0.7,
        timeout: float = 300.0,
        max_attempts: int = 3,
        max_tokens: int | None = None,
        include_usage: bool = False,
        send_reasoning_effort: bool = False,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.temperature = temperature
        self.timeout = timeout
        self.max_attempts = max(1, max_attempts)
        self.max_tokens = max_tokens
        # 官方接口要显式请求才在流式里回 usage；不少本地服务不认这个参数，
        # 会直接 400。所以默认关着，收到多少用多少，没收到就本地估算。
        self.include_usage = include_usage
        # reasoning_effort 同理：OpenAI 兼容服务里只有一部分认这个字段，
        # 不认的会直接 400，所以要用户显式打开才透传。
        self.send_reasoning_effort = send_reasoning_effort
        self.reasoning_effort: str | None = None

    def with_effort(self, effort: str) -> "OpenAICompatProvider":
        """派生一份带推理档位的 provider，原对象不动。

        档位在这里做两件事之一：决定 harness 侧的执行预算（由 loop 负责），
        以及在用户允许时把 reasoning_effort 透传给模型服务（由这里负责）。
        """
        clone = copy.copy(self)
        clone.reasoning_effort = effort_reasoning(effort)
        return clone

    async def stream(self, messages: list[Message], tools: list[dict]) -> AsyncIterator[Chunk]:
        for attempt in range(1, self.max_attempts + 1):
            emitted = False
            try:
                async for chunk in self._stream_once(messages, tools):
                    emitted = True
                    yield chunk
                return
            except ProviderError as exc:
                can_retry = not emitted and attempt < self.max_attempts and _retryable(str(exc))
                if not can_retry:
                    raise
                await asyncio.sleep(2 ** (attempt - 1))

    async def _stream_once(self, messages: list[Message], tools: list[dict]) -> AsyncIterator[Chunk]:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [message.to_openai() for message in messages],
            "temperature": self.temperature,
            "stream": True,
        }
        if self.max_tokens:
            payload["max_tokens"] = self.max_tokens
        if self.include_usage:
            payload["stream_options"] = {"include_usage": True}
        if self.send_reasoning_effort and self.reasoning_effort:
            payload["reasoning_effort"] = self.reasoning_effort
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        calls: dict[int, dict[str, str]] = {}
        finish_reason: str | None = None
        usage: dict[str, int] | None = None
        saw_text = False
        saw_event = False
        saw_done = False

        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(self.timeout, connect=15.0)) as client:
                async with client.stream(
                    "POST",
                    f"{self.base_url}/chat/completions",
                    json=payload,
                    headers=headers,
                ) as response:
                    if response.status_code >= 400:
                        body = (await response.aread()).decode("utf-8", "replace")[:800]
                        raise ProviderError(f"HTTP {response.status_code}: {body}")

                    async for line in response.aiter_lines():
                        if not line or not line.startswith("data:"):
                            continue
                        raw = line[5:].strip()
                        if raw == "[DONE]":
                            saw_done = True
                            break
                        try:
                            event = json.loads(raw)
                        except json.JSONDecodeError:
                            continue
                        saw_event = True

                        # 有的服务把 usage 放在最后一个帧里，有的每帧都带。
                        reported = _normalize_usage(event.get("usage"))
                        if reported:
                            usage = reported

                        choice = (event.get("choices") or [{}])[0]
                        delta = choice.get("delta") or {}

                        # 推理模型（DeepSeek R1 一类）把思考过程放在 reasoning_content，
                        # 有的服务叫 reasoning；都不认就当没有，不影响正文。
                        reasoning = delta.get("reasoning_content") or delta.get("reasoning") or ""
                        if reasoning:
                            yield Chunk(reasoning=reasoning)

                        if delta.get("content"):
                            saw_text = True
                            yield Chunk(text=delta["content"])

                        for part in delta.get("tool_calls") or []:
                            slot = calls.setdefault(part.get("index", 0), {"id": "", "name": "", "arguments": ""})
                            if part.get("id"):
                                slot["id"] = part["id"]
                            function = part.get("function") or {}
                            if function.get("name"):
                                slot["name"] = function["name"]
                            if function.get("arguments"):
                                slot["arguments"] += function["arguments"]

                        if choice.get("finish_reason"):
                            finish_reason = choice["finish_reason"]
        except httpx.HTTPError as exc:
            # 本地小模型服务（LM Studio / Ollama 等）偶尔在生成中途断开连接。
            # 已经拿到正文或工具调用时，把断开当作流结束：保留已生成内容，
            # 不让整轮对话直接失败；一个 chunk 都没收到时才交给重试逻辑。
            if saw_text or calls:
                yield Chunk(
                    tool_calls=_sanitize_tool_calls(calls) if calls else [],
                    finish_reason="disconnected",
                    usage=usage,
                )
                return
            raise ProviderError(f"连接模型服务失败：{exc}") from exc

        if not saw_event:
            # 本地服务在模型未加载 / 请求被拒时偶尔回 200 + 空 body。
            # 把它当成可重试的失败，而不是把空回复当成一次正常完成。
            raise ProviderError("模型服务没有返回任何数据（模型可能未加载或服务拒绝请求）")

        if finish_reason is None and not saw_done:
            # 服务既没给 finish_reason 也没给 [DONE] 就结束了流：
            # 这也是一种中途断开，保留已有内容并明确标记。
            finish_reason = "disconnected"

        if calls:
            yield Chunk(tool_calls=_sanitize_tool_calls(calls), finish_reason=finish_reason, usage=usage)
        else:
            yield Chunk(finish_reason=finish_reason, usage=usage)
