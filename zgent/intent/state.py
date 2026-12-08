"""意图状态：把任务理解表示成可计算的多维分布，供规划与澄清决策消费。"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

DIMENSION_LABELS = {
    "change_kind": "改动类型",
    "target": "目标定位",
    "change": "期望行为",
    "verification": "验证方式",
    "scope": "改动范围",
    "evidence": "证据充分度",
}

OPTION_LABELS = {
    "bug_fix": "修复缺陷",
    "behavior_change": "调整行为",
    "validation": "补充校验",
    "security": "安全修复",
    "performance": "性能优化",
    "refactor": "重构",
    "docs": "文档",
    "feature": "新增功能",
    "learn": "学习原理",
    "explore": "了解现状",
    "explain": "解释概念",
    "known": "已知",
    "unknown": "未知",
    "resolved": "已定位",
    "unresolved": "未定位",
    "specified": "已说明",
    "unspecified": "未说明",
    "single_file": "单文件",
    "multi_file": "跨文件",
    "sufficient": "充分",
    "insufficient": "不足",
}

DEFAULT_WEIGHTS = {
    "change_kind": 0.25,
    "target": 0.30,
    "change": 0.20,
    "verification": 0.20,
    "scope": 0.05,
}

# 澄清得到直接回答后，该维度按定义已经确定；留 3% 残余不确定度，
# 表示回答本身仍可能被误读，而不是宣称绝对确定。
RESOLVED_PROBS = {
    "change": {"specified": 0.97, "unspecified": 0.03},
    "target": {"resolved": 0.97, "unresolved": 0.03},
    "verification": {"known": 0.97, "unknown": 0.03},
    "scope": {"single_file": 0.97, "multi_file": 0.03},
}


def _normalize(probs: dict[str, float]) -> dict[str, float]:
    cleaned = {key: max(0.0, float(value)) for key, value in probs.items() if float(value) > 0}
    total = sum(cleaned.values())
    if total <= 0:
        uniform = 1.0 / len(probs)
        return {key: uniform for key in probs}
    return {key: value / total for key, value in cleaned.items()}


@dataclass
class IntentDimension:
    name: str
    probs: dict[str, float]

    def __post_init__(self) -> None:
        if not self.probs:
            raise ValueError(f"意图维度不能为空：{self.name}")
        self.probs = _normalize(self.probs)

    def entropy(self) -> float:
        """归一化熵，0 表示确定，1 表示完全均匀。"""
        if len(self.probs) <= 1:
            return 0.0
        value = -sum(p * math.log(p) for p in self.probs.values() if p > 0)
        return max(0.0, min(1.0, value / math.log(len(self.probs))))

    def top(self) -> tuple[str, float]:
        key = max(self.probs, key=self.probs.get)
        return key, self.probs[key]

    def decision_uncertainty(self) -> float:
        """澄清决策用的不确定度：1 - 最高概率。

        比熵更贴近“现在是否该问”：0.9/0.1 的熵仍接近 0.47，
        但此时已经足够自信，不该再打扰用户。
        """
        return 1.0 - self.top()[1]

    def unresolved(self) -> float:
        """语义上的“还没解决”概率，而不是分布熵。

        对 known/unknown 这类二值状态，0.9/0.1 的熵与 0.1/0.9 相同，
        但只有 unknown 才意味着需要继续调查或澄清。
        """
        if self.name == "verification":
            return float(self.probs.get("unknown", 0.0))
        if self.name == "target":
            return float(self.probs.get("unresolved", 0.0))
        if self.name == "change":
            return float(self.probs.get("unspecified", 0.0))
        if self.name == "scope":
            return 1.0 - float(self.probs.get("single_file", 0.0))
        if self.name == "evidence":
            return float(self.probs.get("insufficient", 0.0))
        return self.decision_uncertainty()

    def to_dict(self) -> dict[str, Any]:
        top, confidence = self.top()
        return {
            "name": self.name,
            "probs": dict(self.probs),
            "top": top,
            "top_confidence": round(confidence, 4),
            "entropy": round(self.entropy(), 4),
            "unresolved": round(self.unresolved(), 4),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "IntentDimension":
        return cls(name=str(data.get("name") or ""), probs=dict(data.get("probs") or {}))


@dataclass
class IntentState:
    dimensions: dict[str, IntentDimension] = field(default_factory=dict)
    source: str = "rule"
    evidence: list[str] = field(default_factory=list)
    weights: dict[str, float] = field(default_factory=lambda: dict(DEFAULT_WEIGHTS))

    def uncertainty(self, name: str) -> float:
        dimension = self.dimensions.get(name)
        return dimension.entropy() if dimension else 0.0

    def decision_uncertainty(self, name: str) -> float:
        dimension = self.dimensions.get(name)
        return dimension.decision_uncertainty() if dimension else 0.0

    def top_of(self, name: str) -> str:
        dimension = self.dimensions.get(name)
        return dimension.top()[0] if dimension else ""

    def overall(self) -> float:
        available = [name for name in self.dimensions if name in self.weights]
        total = sum(self.weights[name] for name in available) or 1.0
        return sum(self.uncertainty(name) * self.weights[name] for name in available) / total

    def unresolved(self, name: str) -> float:
        dimension = self.dimensions.get(name)
        return dimension.unresolved() if dimension else 0.0

    def overall_unresolved(self) -> float:
        available = [name for name in self.dimensions if name in self.weights]
        total = sum(self.weights[name] for name in available) or 1.0
        return sum(self.unresolved(name) * self.weights[name] for name in available) / total

    def with_resolved(self, dimension: str) -> "IntentState":
        """用户直接回答某个维度后，把它更新为已解决。

        这不是重新打分，而是把「观察到的回答」并入状态：回答本身是证据，
        优先于关键词推断。change_kind 是开放分类，没有单一「已解决」选项，保持不变。
        """
        probs = RESOLVED_PROBS.get(dimension)
        if probs is None or dimension not in self.dimensions:
            return self
        dimensions = dict(self.dimensions)
        dimensions[dimension] = IntentDimension(dimension, dict(probs))
        return IntentState(
            dimensions=dimensions,
            source=self.source,
            evidence=list(self.evidence) + [f"clarified:{dimension}"],
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "overall": round(self.overall(), 4),
            "overall_unresolved": round(self.overall_unresolved(), 4),
            "evidence": list(self.evidence),
            "dimensions": {name: item.to_dict() for name, item in self.dimensions.items()},
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "IntentState":
        dimensions = {
            name: IntentDimension.from_dict(item)
            for name, item in (data.get("dimensions") or {}).items()
        }
        return cls(
            dimensions=dimensions,
            source=str(data.get("source") or "rule"),
            evidence=list(data.get("evidence") or []),
        )

    def as_prompt_block(self) -> str:
        lines = ["意图状态（机器推断，仅作参考；与仓库事实冲突时以仓库为准）："]
        for name, dimension in self.dimensions.items():
            top, confidence = dimension.top()
            label = DIMENSION_LABELS.get(name, name)
            option = OPTION_LABELS.get(top, top)
            lines.append(
                f"- {label}：{option}（置信 {confidence:.2f}，不确定度 {dimension.entropy():.2f}）"
            )
        lines.append(f"- 总体不确定度：{self.overall():.2f}")
        return "\n".join(lines)
