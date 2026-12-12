"""上下文预算与压缩。

harness 的长任务可靠性不取决于模型多聪明，而取决于上下文还装不装得下。
这里做四件事：

1. **估算体积**：不依赖具体 tokenizer，用中英混排的经验值保守估算 token；
2. **整轮保留**：按"轮"切分历史，避免把 assistant 的 tool_calls 和对应的 tool
   结果切散（切散会让 OpenAI 兼容接口直接报错）；
3. **优先压缩旧工具输出**：工具返回是上下文里最占地方、又最容易丢的部分；
4. **摘要回灌**：被丢弃的历史压成一段要点，塞回 system prompt。

摘要失败不阻断运行：退回确定性摘要，保证上下文永远能收口。
"""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass, field
from typing import Protocol

from .types import Message

# 中日韩字符（含全角标点）按 1.5 字 / token 估，其余按 4 字符 / token 估。
_CJK_RE = re.compile(r"[\u2e80-\u9fff\uac00-\ud7af\uf900-\ufaff\uff00-\uffef]")
# 每条消息在协议里的固定开销（role、分隔符等）。
_MESSAGE_OVERHEAD = 4


def estimate_tokens(text: str) -> int:
    """粗略估算一段文本的 token 数。宁可高估，也不要低估到把请求撑爆。"""
    if not text:
        return 0
    cjk = len(_CJK_RE.findall(text))
    other = len(text) - cjk
    return math.ceil(cjk / 1.5) + math.ceil(other / 4)


def message_tokens(message: Message) -> int:
    """估算一条消息（含工具调用）占用的 token。"""
    total = estimate_tokens(message.content) + _MESSAGE_OVERHEAD
    for call in message.tool_calls:
        total += estimate_tokens(call.name) + estimate_tokens(call.arguments) + 4
    return total


def messages_tokens(messages: list[Message]) -> int:
    return sum(message_tokens(message) for message in messages)


def split_turns(history: list[Message]) -> list[list[Message]]:
    """把历史切成轮次：一条 user 消息开启一轮，其后的 assistant/tool 都属于这一轮。

    这样做是为了让裁剪点始终落在轮与轮之间——把 assistant 的 tool_calls 和它
    对应的 tool 结果切散，OpenAI 兼容接口会以 "tool message without
    preceding assistant tool_calls" 报错。
    """
    turns: list[list[Message]] = []
    current: list[Message] = []
    for message in history:
        if message.role == "user" and current:
            turns.append(current)
            current = []
        current.append(message)
    if current:
        turns.append(current)
    return turns


@dataclass
class ContextBudget:
    """一次请求允许占用多少上下文，以及压缩时保留多少最近内容。"""

    max_tokens: int = 12000
    keep_recent_turns: int = 6
    tool_output_limit: int = 1500
    summary_chars: int = 2000

    def validate(self) -> None:
        if self.max_tokens < 512:
            raise ValueError("上下文预算至少为 512 token")
        if self.keep_recent_turns < 1:
            raise ValueError("keep_recent_turns 至少为 1")
        if self.tool_output_limit < 200:
            raise ValueError("tool_output_limit 至少为 200 字符")
        if self.summary_chars < 200:
            raise ValueError("summary_chars 至少为 200 字符")


@dataclass
class FitResult:
    """一次裁剪的结果，用于向上层汇报发生了什么。"""

    messages: list[Message] = field(default_factory=list)
    summary: str = ""
    dropped_messages: int = 0
    dropped_tokens: int = 0
    kept_tokens: int = 0
    truncated_outputs: int = 0
    over_budget: bool = False

    def to_dict(self) -> dict[str, object]:
        return {
            "dropped_messages": self.dropped_messages,
            "dropped_tokens": self.dropped_tokens,
            "kept_tokens": self.kept_tokens,
            "truncated_outputs": self.truncated_outputs,
            "summary_chars": len(self.summary),
            "over_budget": self.over_budget,
        }


class Summarizer(Protocol):
    """把一段历史压缩成要点文本。"""

    async def summarize(self, messages: list[Message]) -> str: ...


def deterministic_summary(messages: list[Message], limit: int = 1200) -> str:
    """不依赖模型的兜底摘要：抽取每条消息的一行要点。

    摘要器失败时用它，保证上下文永远收得回来。
    """
    lines: list[str] = []
    for message in messages:
        text = " ".join((message.content or "").split())
        if message.role == "user" and text:
            lines.append(f"- 用户要求：{text[:160]}")
        elif message.role == "assistant" and text:
            lines.append(f"- 助手交付：{text[:160]}")
        elif message.role == "tool" and text:
            lines.append(f"- 工具结果（{message.name or 'tool'}）：{text[:120]}")
    if not lines:
        return ""
    return "\n".join(lines)[:limit]


class ModelSummarizer:
    """用同一个模型把早期历史压成要点；失败时退回确定性摘要。"""

    SYSTEM = """[ZGENT:SUMMARY]
你在压缩一段历史对话，让后续任务能在更短的上下文里继续。
只输出不超过 8 条要点，每行一条，必须保留：
- 用户的真实目标与明确约束；
- 已经查证过的事实（不要重新编造）；
- 已经产出的交付物及其路径；
- 尚未完成的事和下一步；
- 关键的命令、路径与错误信息。
不要输出评价、不要输出客套话、不要编造历史里没有的内容。"""

    def __init__(self, provider, timeout: float = 45.0) -> None:
        self.provider = provider
        self.timeout = timeout

    async def summarize(self, messages: list[Message]) -> str:
        from .types import Message as _Message  # 局部导入避免循环依赖

        payload = "\n".join(
            f"[{message.role}{'/' + message.name if message.name else ''}] "
            f"{(message.content or '').strip()[:1200]}"
            for message in messages
        )
        request = [
            _Message(role="system", content=self.SYSTEM),
            _Message(role="user", content=payload[:24000]),
        ]
        parts: list[str] = []
        async for chunk in self.provider.stream(request, []):
            if chunk.text:
                parts.append(chunk.text)
        return "".join(parts).strip()


class ContextManager:
    """按预算裁剪上下文，并把被丢弃的历史压缩成摘要。

    状态是**跨轮次**的：被摘要掉的历史不会每一步都重新摘要，而是增量合并，
    所以长会话的额外开销只有第一次。
    """

    def __init__(self, budget: ContextBudget, summarizer: Summarizer | None = None) -> None:
        self.budget = budget
        self.summarizer = summarizer
        self._carry = ""
        self._summarized_count = 0
        self._fingerprint = ""

    # ------------------------------------------------------------------ 预算

    def squeeze(self, factor: float = 0.5) -> None:
        """上下文超限时收紧预算：砍掉一半的余量，必要时再多砍一点。"""
        self.budget = ContextBudget(
            max_tokens=max(512, int(self.budget.max_tokens * factor)),
            keep_recent_turns=self.budget.keep_recent_turns,
            tool_output_limit=max(200, int(self.budget.tool_output_limit * factor)),
            summary_chars=self.budget.summary_chars,
        )

    # ------------------------------------------------------------------ 裁剪

    async def fit(self, messages: list[Message]) -> FitResult:
        """把消息列表裁进预算，返回裁剪后的消息与需要回灌的摘要。"""
        if not messages:
            return FitResult()

        system = messages[0]
        history = messages[1:]
        budget = self.budget

        system_cost = message_tokens(system)
        limit = max(512, budget.max_tokens - system_cost)

        turns = split_turns(history)
        if not turns:
            return FitResult(messages=list(messages), kept_tokens=system_cost)

        minimum = max(1, min(budget.keep_recent_turns, len(turns)))
        kept: list[list[Message]] = []
        used = 0
        for turn in reversed(turns):
            cost = sum(message_tokens(message) for message in turn)
            mandatory = len(kept) < minimum
            if kept and not mandatory and used + cost > limit:
                break
            kept.append(turn)
            used += cost
        kept.reverse()

        dropped_turns = turns[: len(turns) - len(kept)]
        truncated = self._truncate_tool_outputs(kept)
        used = sum(message_tokens(message) for turn in kept for message in turn)

        # 强制保留的最近几轮也可能超预算；这时从最老的一轮开始继续丢。
        while used > limit and len(kept) > 1:
            overflow = kept.pop(0)
            dropped_turns.insert(0, overflow)
            truncated += self._truncate_tool_outputs(kept)
            used = sum(message_tokens(message) for turn in kept for message in turn)

        flat_kept = [message for turn in kept for message in turn]
        dropped = [message for turn in dropped_turns for message in turn]
        summary = await self._merge_summary(dropped)

        return FitResult(
            messages=[system, *flat_kept],
            summary=summary,
            dropped_messages=len(dropped),
            dropped_tokens=sum(message_tokens(message) for message in dropped),
            kept_tokens=used,
            truncated_outputs=truncated,
            over_budget=used > limit,
        )

    # ------------------------------------------------------------- 内部方法

    def _truncate_tool_outputs(self, kept: list[list[Message]]) -> int:
        """压缩保留轮次里的旧工具输出；最新一轮给更宽的额度。"""
        count = 0
        newest = len(kept) - 1
        for index, turn in enumerate(kept):
            limit = self.budget.tool_output_limit * (3 if index == newest else 1)
            for message in turn:
                if message.role != "tool" or not message.content:
                    continue
                if len(message.content) <= limit:
                    continue
                message.content = (
                    message.content[:limit]
                    + f"\n...[工具输出已压缩，原长度 {len(message.content)} 字符]"
                )
                count += 1
        return count

    async def _merge_summary(self, dropped: list[Message]) -> str:
        """把新丢弃的历史并进已有摘要。

        历史只会往后追加，所以已经摘要过的前缀不需要重来；只有新增的部分
        需要再摘要一次。
        """
        if not dropped:
            return self._carry

        fingerprint = self._fingerprint_of(dropped[0])
        if fingerprint != self._fingerprint:
            # 上下文被换掉了（例如开了新会话），旧的摘要作废。
            self._carry = ""
            self._summarized_count = 0
            self._fingerprint = fingerprint

        fresh = dropped[self._summarized_count :]
        self._summarized_count = len(dropped)
        if fresh:
            text = await self._summarize(fresh)
            if text:
                self._carry = f"{self._carry}\n{text}".strip() if self._carry else text
        if len(self._carry) > self.budget.summary_chars:
            self._carry = self._carry[: self.budget.summary_chars] + "\n...[摘要已截断]"
        return self._carry

    async def _summarize(self, messages: list[Message]) -> str:
        if self.summarizer is not None:
            try:
                text = await self.summarizer.summarize(messages)
                if text and text.strip():
                    return text.strip()[: self.budget.summary_chars]
            except Exception:
                pass  # 摘要失败不是致命错误，退回确定性摘要
        return deterministic_summary(messages, limit=self.budget.summary_chars)

    @staticmethod
    def _fingerprint_of(message: Message) -> str:
        raw = f"{message.role}|{(message.content or '')[:200]}"
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


CONTEXT_ERROR_MARKERS = (
    "context length",
    "context_length",
    "maximum context",
    "max_tokens is too large",
    "too many tokens",
    "reduce the length",
    "prompt is too long",
    "context size",
    "available context",
    "exceeds the context",
    "n_ctx",
    "上下文过长",
    "超出上下文",
    "token 超限",
)


def looks_like_context_error(message: str) -> bool:
    """判断报错是不是"上下文装不下"，这类错误值得先压缩再重试。"""
    lowered = message.lower()
    return any(marker in lowered for marker in CONTEXT_ERROR_MARKERS)
