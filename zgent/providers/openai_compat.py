from __future__ import annotations

import asyncio
import json
from typing import Any, AsyncIterator

import httpx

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
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.temperature = temperature
        self.timeout = timeout
        self.max_attempts = max(1, max_attempts)
        self.max_tokens = max_tokens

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
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        calls: dict[int, dict[str, str]] = {}
        finish_reason: str | None = None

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
                            break
                        try:
                            event = json.loads(raw)
                        except json.JSONDecodeError:
                            continue

                        choice = (event.get("choices") or [{}])[0]
                        delta = choice.get("delta") or {}

                        if delta.get("content"):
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
            raise ProviderError(f"连接模型服务失败：{exc}") from exc

        if calls:
            yield Chunk(tool_calls=_sanitize_tool_calls(calls), finish_reason=finish_reason)
        else:
            yield Chunk(finish_reason=finish_reason)
