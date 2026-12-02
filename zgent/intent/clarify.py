"""成本敏感澄清：只在内核不确定且猜错代价高时打扰用户。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from ..profile.intent import VERIFICATION_QUESTION
from .state import IntentState

COSTS = {
    "verification": 1.0,
    "target": 0.9,
    "change": 0.8,
    "scope": 0.4,
    "change_kind": 0.3,
}

QUESTIONS = {
    "verification": VERIFICATION_QUESTION,
    "target": "这次要改哪个文件或模块？",
    "change": "你希望把它改成什么样？",
    "change_kind": "这次更偏向修复现有行为，还是调整成新的行为？",
    "scope": "只改一个文件，还是允许跨文件修改？",
}

THRESHOLD = 0.5


@dataclass
class ClarificationDecision:
    dimension: str
    question: str
    reason: str
    gain: float


def _ask_score(state: IntentState, dimension: str) -> float:
    return state.unresolved(dimension)


def decide_clarification(
    state: IntentState,
    asked: Iterable[str] = (),
    threshold: float = THRESHOLD,
    allowed: Iterable[str] | None = None,
) -> ClarificationDecision | None:
    """选择「不确定度 × 猜错代价」最大且超过阈值的维度，没有则不问。"""
    skip = set(asked)
    permit = set(allowed) if allowed is not None else None
    candidates: list[tuple[float, str, float]] = []
    for dimension, cost in COSTS.items():
        if dimension in skip:
            continue
        if permit is not None and dimension not in permit:
            continue
        score = _ask_score(state, dimension)
        gain = score * cost
        if gain >= threshold:
            candidates.append((gain, dimension, score))

    if not candidates:
        return None

    gain, dimension, score = max(candidates)
    reason = (
        f"不确定度 {score:.2f} × 猜错代价 {COSTS[dimension]:.2f} "
        f"= {gain:.2f} ≥ 阈值 {threshold:.2f}"
    )
    return ClarificationDecision(
        dimension=dimension,
        question=QUESTIONS[dimension],
        reason=reason,
        gain=gain,
    )
