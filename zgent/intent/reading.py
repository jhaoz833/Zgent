"""意图读数：面板语言与内核状态之间的中间层。

`IntentState` 是为决策（澄清、消融）设计的概率分布；`IntentReading` 是为人看
（和给面板画）准备的读数。两者分开，是因为它们服务不同的消费者：

- 决策要概率分布、要熵、要能算「不确定度 × 猜错代价」；
- 面板要一句话、要几条可读的维度、要「还差什么」和「打算问什么」。

规则版打分器与模型版分析器都产出 `IntentReading`，面板因此不需要知道
意图是谁推断出来的，只认这一个结构。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .clarify import decide_clarification
from .state import DIMENSION_LABELS, OPTION_LABELS, IntentState

# 面板上按这个顺序排：先「要做什么」，再「改哪儿」，最后才是范围这类次要维度。
DIMENSION_ORDER = ("change_kind", "target", "change", "verification", "scope")

SOURCE_LABELS = {
    "rule": "规则推断",
    "model": "模型分析",
}


def _label_dimension(name: str) -> str:
    return DIMENSION_LABELS.get(name, name)


def _label_option(key: str) -> str:
    return OPTION_LABELS.get(key, key)


@dataclass
class IntentReading:
    """一次意图推断的结果，事件与 API 都直接序列化这个结构。"""

    summary: str = ""
    confidence: float = 0.0
    dimensions: list[dict[str, Any]] = field(default_factory=list)
    ambiguities: list[str] = field(default_factory=list)
    clarify: str = ""
    clarify_reason: str = ""
    # 澄清选项：把「这句话可能是什么意思」列成两三条，供用户点选。
    # 意图分析该帮用户想清楚要问什么，而不是向用户索要参数。
    options: list[str] = field(default_factory=list)
    source: str = "rule"
    latency_ms: int = 0
    # 模型版失败时保留规则版读数，并把失败原因带出来，而不是静默降级。
    fallback: str = ""
    # 会话主线：把「这一次想干什么」和「这一整段对话在干什么」分开。
    # 单轮意图每轮都会变，主线才是用户真正在做的那件事。
    thread: str = ""
    thread_turns: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "summary": self.summary,
            "confidence": round(float(self.confidence), 4),
            "dimensions": [
                {
                    "name": item.get("name", ""),
                    "label": item.get("label", ""),
                    "value": item.get("value", ""),
                    "confidence": round(float(item.get("confidence", 0.0)), 4),
                    "unresolved": round(float(item.get("unresolved", 0.0)), 4),
                }
                for item in self.dimensions
            ],
            "ambiguities": list(self.ambiguities),
            "clarify": self.clarify,
            "clarify_reason": self.clarify_reason,
            "options": list(self.options),
            "source": self.source,
            "source_label": SOURCE_LABELS.get(self.source, self.source),
            "latency_ms": int(self.latency_ms),
            "fallback": self.fallback,
            "thread": self.thread,
            "thread_turns": int(self.thread_turns),
        }


# 这三类不是「改代码」，没有目标文件与期望行为可言；把代码任务的那几个
# 维度拼进摘要只会得到「学习原理 · 目标未定位」这种自相矛盾的话。
NARRATIVE_KINDS = {"learn", "explore", "explain"}


def _summary_from_state(state: IntentState) -> str:
    """把多维状态压成一句能读的话。

    不做花哨的自然语言生成：面板要的是「现在系统认为你要干什么」，
    机械拼接反而不会误导。但拼之前要先确认真的识别出了东西——
    规则版对任何输入都会给每个选项一个基础分，直接取 top 会把
    「你好」也说成「修复缺陷」。
    """
    kind = state.dimensions.get("change_kind")
    kind_confident = kind is not None and kind.top()[1] >= 0.2
    target = state.dimensions.get("target")
    target_known = target is not None and target.unresolved() < 0.5

    if not kind_confident and not target_known:
        return "还没有识别出明确意图"

    parts: list[str] = []
    if kind_confident and kind is not None:
        top_kind = kind.top()[0]
        parts.append(_label_option(top_kind))
        # 自然语言任务到此为止：它没有「改哪个文件」「改成什么样」这回事。
        if top_kind in NARRATIVE_KINDS:
            return parts[0]
    if target_known and target is not None:
        parts.append(f"目标{_label_option(target.top()[0])}")
    change = state.top_of("change")
    if change and change != "specified":
        parts.append("期望行为未说明")
    return " · ".join(parts) if parts else "还没有识别出明确意图"


def reading_from_state(
    state: IntentState,
    *,
    latency_ms: int = 0,
    fallback: str = "",
) -> IntentReading:
    """规则版分布 → 读数。

    规则版没有「模型版」那么细的语言能力，所以它的维度读数直接取自
    各维度的 top 选项与置信度；澄清建议交给成本敏感决策函数，
    这样规则版与模型版在面板上长得一样，只是 `source` 不同。
    """
    kind_dim = state.dimensions.get("change_kind")
    narrative = (
        kind_dim is not None
        and kind_dim.top()[1] >= 0.2
        and kind_dim.top()[0] in NARRATIVE_KINDS
    )

    # 自然语言任务（学习 / 了解 / 解释）根本没有「改哪个文件、改成什么样」
    # 这回事。把这些维度留在面板上既显示「未定位」又拉低总把握，是纯噪声。
    kept = ("change_kind",) if narrative else DIMENSION_ORDER

    dimensions: list[dict[str, Any]] = []
    for name in kept:
        dimension = state.dimensions.get(name)
        if dimension is None:
            continue
        top, _raw_confidence = dimension.top()
        unresolved = dimension.unresolved()
        # 面板要的是「这个维度有没有定下来」，不是「模型有多相信它没定下来」。
        # 对 target / change / verification 这类是否定的维度，直接取 top 概率
        # 会出现「未定位 0.85」这种反直觉读数，所以统一用 1 - 未解决概率。
        dimensions.append(
            {
                "name": name,
                "label": "任务类型" if (narrative and name == "change_kind") else _label_dimension(name),
                "value": _label_option(top),
                "confidence": max(0.0, min(1.0, 1.0 - unresolved)),
                "unresolved": unresolved,
            }
        )

    # 规则版的不确定度是「还差什么」的直接来源：超过决策阈值才出现在面板上。
    ambiguities: list[str] = []
    if not narrative:
        for name in DIMENSION_ORDER:
            dimension = state.dimensions.get(name)
            if dimension is None:
                continue
            if dimension.unresolved() >= 0.5:
                top, _confidence = dimension.top()
                ambiguities.append(f"{_label_dimension(name)}：{_label_option(top)}")

    # 自然语言任务的把握就是「类型判断有多确定」；混进来的其它维度只会把它压到 0.3。
    confidence = (
        max(0.0, 1.0 - kind_dim.unresolved())
        if narrative and kind_dim is not None
        else max(0.0, 1.0 - state.overall())
    )
    decision = None if narrative else decide_clarification(state)
    return IntentReading(
        summary=_summary_from_state(state),
        confidence=confidence,
        dimensions=dimensions,
        ambiguities=ambiguities,
        clarify=decision.question if decision else "",
        clarify_reason=decision.reason if decision else "",
        source="rule",
        latency_ms=latency_ms,
        fallback=fallback,
    )
