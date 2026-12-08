"""模型版意图分析：让当前接入的模型自己说「用户此刻想做什么」。

与规则版的分工：

- 规则版关键词打分，零延迟、零成本，但只认词表，遇到没见过的说法就退化；
- 模型版读原句，能处理规则版覆盖不到的表达，代价是一次额外调用。

因此二者的使用方式不是二选一：运行时先给规则版读数，再异步换上模型版。
模型版失败、超时或返回不合法 JSON 时，面板继续用规则版，并明确标注降级来源，
不把失败伪装成结论。
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any

from ..providers.base import Provider
from ..types import Message
from .reading import DIMENSION_ORDER, IntentReading

# 面板要的是「此刻」，不是「全局画像」；给太多历史反而让它把长期偏好
# 混进当前任务。只带最近几条用户原话，够判断指代与追问即可。
MAX_HISTORY_TURNS = 3

DEFAULT_TIMEOUT = 15.0

PROMPT = """读用户这句话，判断他真正想问什么。只输出一行 JSON，不要解释：
{"summary":"本轮意图，12字内","kind":"修复缺陷|调整行为|补充校验|安全修复|性能优化|重构|文档|新增功能|学习原理|了解现状|解释概念|其他","unclear":"哪里有歧义，没有就空串","ask":"把歧义变成二选一的问题，没有就空串","options":["可能的意思A","可能的意思B"],"thread":"整段对话的主线，15字内","confidence":0.8}

kind 只能取上述值之一。thread 顺着已有主线写，话题真转向才改写。
ask 帮用户确认他到底想问什么，不是索要参数：「用什么命令验证」应问「你想知道的是哪种？」，options 给两种可能的理解。不要问「哪个模块」这类让你好干活的信息。没歧义就留空。"""


class IntentAnalysisError(RuntimeError):
    """模型版意图分析失败：超时、调用异常或返回不可解析。"""


def _extract_json(text: str) -> dict[str, Any]:
    """从模型输出里抠出 JSON 对象。

    模型经常裹一层 ```json 或先说一句「好的」，所以按首尾大括号截取，
    而不是要求它严格只输出 JSON——要求严格只会换来更多失败。
    """
    raw = str(text or "").strip()
    if not raw:
        raise IntentAnalysisError("模型没有返回内容")
    fenced = re.match(r"^```(?:json)?\s*(.*?)\s*```$", raw, re.S)
    if fenced:
        raw = fenced.group(1).strip()
    start = raw.find("{")
    end = raw.rfind("}")
    if start < 0 or end <= start:
        raise IntentAnalysisError("模型输出里没有 JSON 对象")
    try:
        data = json.loads(raw[start : end + 1])
    except json.JSONDecodeError as exc:
        raise IntentAnalysisError(f"JSON 解析失败：{exc}") from exc
    if not isinstance(data, dict):
        raise IntentAnalysisError("JSON 顶层不是对象")
    return data


def _clamp(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return max(0.0, min(1.0, number))


def _clean_dimensions(items: Any) -> list[dict[str, Any]]:
    """按固定顺序整理维度，丢掉模型偶发的空项与重复项。"""
    by_name: dict[str, dict[str, Any]] = {}
    if isinstance(items, list):
        for item in items:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            if not name or name in by_name:
                continue
            by_name[name] = {
                "name": name,
                "label": _dimension_label(name),
                "value": str(item.get("value") or "").strip() or "未说明",
                "confidence": _clamp(item.get("confidence")),
                "unresolved": round(1.0 - _clamp(item.get("confidence")), 4),
            }
    ordered = [by_name[name] for name in DIMENSION_ORDER if name in by_name]
    ordered.extend(item for name, item in by_name.items() if name not in DIMENSION_ORDER)
    return ordered


def _dimension_label(name: str) -> str:
    from .state import DIMENSION_LABELS

    return DIMENSION_LABELS.get(name, name)


def _clean_list(value: Any, limit: int = 3) -> list[str]:
    if not isinstance(value, list):
        return []
    cleaned = [str(item).strip() for item in value if str(item).strip()]
    return cleaned[:limit]


class LLMIntentAnalyzer:
    """用当前 provider 推断意图；只做一次短调用，不做流式展示。"""

    name = "model"

    def __init__(
        self,
        provider: Provider,
        timeout: float = DEFAULT_TIMEOUT,
        history_turns: int = MAX_HISTORY_TURNS,
        health: dict[str, int] | None = None,
    ) -> None:
        self.provider = provider
        self.timeout = timeout
        self.history_turns = history_turns
        # 跨轮共享的体能记录：连续超时就自动收紧上限。开源场景下用户可能接的是
        # 很慢的本地模型，不能指望每个人都先去设置里调参才能用。
        self.health = health

    def _effective_timeout(self) -> float:
        if not self.health:
            return self.timeout
        timeouts = int(self.health.get("timeouts", 0))
        if timeouts >= 3:
            return min(self.timeout, 4.0)
        if timeouts >= 1:
            return min(self.timeout, 8.0)
        return self.timeout

    def _note_timeout(self) -> None:
        if self.health is not None:
            self.health["timeouts"] = int(self.health.get("timeouts", 0)) + 1

    def _note_success(self) -> None:
        if self.health is not None:
            self.health["timeouts"] = 0

    def _messages(
        self,
        goal: str,
        history: list[dict[str, str]] | None,
        thread: str = "",
    ) -> list[Message]:
        messages = [Message(role="system", content=PROMPT)]
        # 主线单独给一条 system：它跨轮存在，不该被历史窗口裁掉，
        # 也不该混进「最近的对话」里让模型以为是某一句用户原话。
        if thread:
            messages.append(Message(role="system", content=f"已有主线：{thread}"))
        for item in (history or [])[-self.history_turns :]:
            content = str(item.get("content") or "").strip()
            if not content:
                continue
            role = "assistant" if item.get("role") == "assistant" else "user"
            messages.append(Message(role=role, content=content[:600]))
        messages.append(Message(role="user", content=goal))
        return messages

    async def analyze(
        self,
        goal: str,
        history: list[dict[str, str]] | None = None,
        thread: str = "",
    ) -> IntentReading:
        started = time.monotonic()
        timeout = self._effective_timeout()
        try:
            text = await asyncio.wait_for(
                self._collect(self._messages(goal, history, thread)),
                timeout=timeout,
            )
        except asyncio.TimeoutError as exc:
            self._note_timeout()
            raise IntentAnalysisError(f"意图分析超时（{timeout:.0f}s）") from exc

        # 没超时就说明服务速度可用，把体能记录清零（哪怕后面 JSON 格式不对）。
        self._note_success()

        data = _extract_json(text)
        summary = str(data.get("summary") or "").strip()
        if not summary:
            raise IntentAnalysisError("模型没有给出意图摘要")

        confidence = _clamp(data.get("confidence"))
        # 新格式只要求一个 kind：在 14 tok/s 的本地模型上，输出五个维度对象要十几秒，
        # 而面板真正需要的就是「这是什么类型的任务 + 有多大把握」。
        # dimensions 分支保留，兼容模型沿用缓存里的旧提示。
        dimensions = _clean_dimensions(data.get("dimensions"))
        if not dimensions:
            kind = str(data.get("kind") or "").strip()
            if kind:
                dimensions = [
                    {
                        "name": "change_kind",
                        "label": "任务类型",
                        "value": kind[:24],
                        "confidence": confidence,
                        "unresolved": round(1.0 - confidence, 4),
                    }
                ]
        if not dimensions:
            raise IntentAnalysisError("模型没有给出任务类型")

        # unclear 是「这句话哪里可能有歧义」，对应面板「还没定下来」；
        # 旧字段 gaps 语义相近，一并兼容。
        unclear = str(data.get("unclear") or data.get("gaps") or "").strip()[:80]
        ambiguities = _clean_list(data.get("ambiguities"))
        if unclear and unclear not in ambiguities:
            ambiguities.insert(0, unclear)

        return IntentReading(
            summary=summary[:120],
            confidence=confidence,
            dimensions=dimensions,
            ambiguities=ambiguities,
            # ask 是「你想问的是哪种」，options 是那几种读法；两者配套出现。
            clarify=str(data.get("ask") or data.get("clarify") or "").strip()[:160],
            clarify_reason="",
            options=_clean_list(data.get("options"), limit=4),
            source="model",
            latency_ms=int((time.monotonic() - started) * 1000),
            # 模型没给主线就留空，由调用方用上一轮的主线兜底，绝不把本轮摘要
            # 冒充成主线——那会让主线每轮都被短句覆盖，回到「没有主线」。
            thread=str(data.get("thread") or "").strip()[:80],
        )

    async def _collect(self, messages: list[Message]) -> str:
        parts: list[str] = []
        # 不给工具：意图分析只需要读这句话，给它工具只会让它去翻文件。
        async for chunk in self.provider.stream(messages, []):
            if not chunk.text:
                continue
            parts.append(chunk.text)
            # 本地模型常在 JSON 之后继续啰嗦（"希望这个回答对你有帮助…"）。
            # 一旦顶层大括号闭合且能解析，立刻停止消费并关闭流：
            # 少等的这几秒，直接就是用户少等的首字延迟。
            text = "".join(parts)
            start = text.find("{")
            if start >= 0 and text.rstrip().endswith("}"):
                try:
                    json.loads(text[start:])
                except json.JSONDecodeError:
                    continue
                break
        return "".join(parts)
