"""P2 确定性推断：把信号流聚合成可审阅的假设。

只做「计数 → 置信 → 衰减 → 冲突合并」四步，全部确定性、可复算：
- 同一假设至少出现 min_evidence 次才会被提出，避免一次噪声就成结论
- 置信度随证据条数线性上升，并随最近一次证据的时间半衰
- 同一作用域内成功与失败冲突时，按偏向程度降权，并单独标注「结果不稳定」
- 只写 source=inferred 的假设，用户明说（stated）的假设永不覆盖，也不接进 prompt
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from .store import BeliefNode, ProfileStore

HALF_LIFE_DAYS = 14.0
MIN_EVIDENCE = 2
CONFIDENCE_FLOOR = 0.2
CONFIDENCE_CAP = 0.85


@dataclass
class Candidate:
    scope: str
    type: str
    text: str
    ids: list[str] = field(default_factory=list)
    count: int = 0
    last_ts: float = 0.0
    penalty: float = 1.0


def _all_signals(store: ProfileStore) -> list[dict]:
    total = store.count_signals()
    return store.signals(limit=total) if total else []


def _count_confidence(count: int, base: float = 0.4, step: float = 0.1) -> float:
    return min(CONFIDENCE_CAP, base + step * max(0, count - 1))


def _decay(confidence: float, age_seconds: float, half_life_days: float) -> float:
    if age_seconds <= 0 or half_life_days <= 0:
        return confidence
    return confidence * 0.5 ** (age_seconds / (half_life_days * 86400))


def _conflict_penalty(passed: int, failed: int) -> float:
    """成功与失败势均力敌时接近 0（冲突），一边倒时接近 1（一致）。"""
    total = passed + failed
    if total <= 0:
        return 1.0
    return abs(passed - failed) / total


def _candidates(signals: list[dict]) -> dict[tuple[str, str, str], Candidate]:
    buckets: dict[tuple[str, str, str], Candidate] = {}
    passed: dict[str, int] = {}
    failed: dict[str, int] = {}
    task_ids: dict[str, list[str]] = {}
    task_ts: dict[str, float] = {}

    def add(scope: str, belief_type: str, text: str, signal: dict) -> None:
        key = (scope, belief_type, text)
        item = buckets.get(key)
        if item is None:
            item = Candidate(scope, belief_type, text)
            buckets[key] = item
        item.ids.append(str(signal.get("id") or ""))
        item.count += 1
        item.last_ts = max(item.last_ts, float(signal.get("ts") or 0.0))

    for signal in signals:
        scope = str(signal.get("scope") or "global")
        name = str(signal.get("name") or "")
        if name.startswith("failed:"):
            check = name.split(":", 1)[1].strip()
            if check:
                add(scope, "blocker", f"验收项「{check}」反复未通过", signal)
        elif name == "needed_retry":
            add(scope, "ability", "需要多轮尝试才能通过验证", signal)
        elif name == "open_question":
            payload = signal.get("payload") or {}
            for question in payload.get("questions") or []:
                text = str(question).strip()
                if text:
                    add(scope, "topic", f"反复提出的未决问题：{text[:60]}", signal)
        elif name == "task_passed":
            passed[scope] = passed.get(scope, 0) + 1
        elif name == "task_failed":
            failed[scope] = failed.get(scope, 0) + 1
            add(scope, "blocker", "任务在该项目内反复失败", signal)

        if name in {"task_passed", "task_failed"}:
            task_ids.setdefault(scope, []).append(str(signal.get("id") or ""))
            task_ts[scope] = max(task_ts.get(scope, 0.0), float(signal.get("ts") or 0.0))

    for scope, failed_count in failed.items():
        passed_count = passed.get(scope, 0)
        penalty = _conflict_penalty(passed_count, failed_count)
        key = (scope, "blocker", "任务在该项目内反复失败")
        if key in buckets:
            buckets[key].penalty = penalty
        if penalty < 0.34 and passed_count + failed_count >= 4:
            buckets[(scope, "topic", "该项目的任务结果不稳定")] = Candidate(
                scope=scope,
                type="topic",
                text="该项目的任务结果不稳定",
                ids=list(task_ids.get(scope) or []),
                count=passed_count + failed_count,
                last_ts=task_ts.get(scope, 0.0),
            )
    return buckets


def infer(
    store: ProfileStore,
    half_life_days: float = HALF_LIFE_DAYS,
    min_evidence: int = MIN_EVIDENCE,
    now: float | None = None,
) -> list[BeliefNode]:
    """从信号流推出假设并落盘，返回本轮刷新的假设。"""
    signals = _all_signals(store)
    moment = time.time() if now is None else now
    refreshed: list[BeliefNode] = []

    for candidate in _candidates(signals).values():
        if candidate.count < min_evidence:
            continue
        confidence = _count_confidence(candidate.count) * candidate.penalty
        confidence = _decay(confidence, moment - candidate.last_ts, half_life_days)
        if confidence < CONFIDENCE_FLOOR:
            continue

        node = store.find(candidate.scope, candidate.type, candidate.text)
        if node is not None and node.source == "stated":
            continue
        if node is None:
            node = BeliefNode.create(
                candidate.scope,
                candidate.type,
                candidate.text,
                source="inferred",
                confidence=confidence,
                evidence_ids=candidate.ids,
                ttl_days=half_life_days * 2,
            )
        else:
            node.confidence = confidence
            node.evidence_ids = sorted({*node.evidence_ids, *candidate.ids})
            node.status = "active"
            node.updated_at = moment
            node.expires_at = moment + half_life_days * 2 * 86400
        refreshed.append(store.upsert(node))

    kept = {node.id for node in refreshed}
    for node in store.beliefs():
        if node.source != "inferred" or node.id in kept or node.status != "active":
            continue
        if node.expires_at <= moment:
            node.status = "expired"
            node.updated_at = moment
            store.upsert(node)
    return refreshed
