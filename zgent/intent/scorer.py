"""G1 规则版意图打分器：作为时序内核的降级基线（B0）。

接口固定为 score(goal, test_command, beliefs, read_files, min_files)，
后续 G2 用双尺度状态模型替换实现，读路径与指标不变。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable, Protocol

from .state import IntentDimension, IntentState

CHANGE_OPTIONS = (
    "bug_fix",
    "behavior_change",
    "validation",
    "security",
    "performance",
    "refactor",
    "docs",
    "feature",
    # 下面三类不是「改代码」，而是自然语言任务。没有它们，规则版面对
    # 「了解这个项目」「学习 LLM 是怎么做的」只能给出同一份噪声读数，
    # 面板看起来就像没更新。
    "learn",
    "explore",
    "explain",
)

CHANGE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "bug_fix": ("修复", "修一下", "出错", "错误", "不对", "异常", "失败", "负数", "丢了", "丢失", "偏大", "偏小", "少算", "多算"),
    "behavior_change": ("改成", "调整", "希望", "应该", "想要", "变成"),
    "validation": ("校验", "验证", "检查", "判断", "拦截"),
    "security": ("安全", "越界", "注入", "泄露", "隐患"),
    "performance": ("性能", "慢", "卡顿", "优化", "加速"),
    "refactor": ("重构", "整理", "结构", "命名", "拆分"),
    "docs": ("文档", "注释", "说明"),
    "feature": ("新增", "支持", "增加", "扩展", "实现"),
    "learn": ("学习", "学会", "教我", "入门", "从零", "搞懂", "掌握", "怎么弄", "怎么做出来", "怎么实现"),
    "explore": ("了解", "看看", "梳理", "调研", "概览", "熟悉", "认识一下", "这个项目"),
    "explain": ("解释", "为什么", "是什么", "区别", "含义", "讲讲", "原理"),
}

SCOPE_KEYWORDS = ("多个", "批量", "跨文件", "所有", "整体", "兼容", "接口")

CHANGE_MARKERS = ("改成", "改为", "应该", "应当", "期望", "希望", "而不是", "需要返回", "入参是", "目标是")


class IntentScorer(Protocol):
    def score(
        self,
        goal: str,
        test_command: str = "",
        beliefs: Iterable[Any] = (),
        read_files: Iterable[str] = (),
        min_files: int = 2,
        known_files: Iterable[str] = (),
    ) -> IntentState: ...


def _change_kind(goal: str) -> IntentDimension:
    probs = {option: 0.1 for option in CHANGE_OPTIONS}
    text = f" {goal} "
    for option, words in CHANGE_KEYWORDS.items():
        hits = sum(1 for word in words if word in text)
        if hits:
            probs[option] += 0.55 + 0.1 * min(2, hits - 1)
    return IntentDimension("change_kind", probs)


def _verification(test_command: str) -> IntentDimension:
    if test_command.strip():
        return IntentDimension("verification", {"known": 0.9, "unknown": 0.1})
    return IntentDimension("verification", {"known": 0.1, "unknown": 0.9})


def _scope(goal: str, beliefs: Iterable[Any]) -> IntentDimension:
    probs = {"single_file": 0.75, "multi_file": 0.25}
    if any(word in goal for word in SCOPE_KEYWORDS):
        probs = {"single_file": 0.3, "multi_file": 0.7}
    belief_texts = " ".join(str(getattr(node, "text", "")) for node in beliefs)
    if any(word in belief_texts for word in ("跨文件", "多文件", "整体")):
        probs["multi_file"] += 0.1
    return IntentDimension("scope", probs)


def _target(
    goal: str,
    known_files: Iterable[str],
    read_files: Iterable[str],
) -> IntentDimension:
    text = str(goal or "").lower().replace("\\", "/")
    files = [str(item).replace("\\", "/") for item in known_files if str(item).strip()]
    named = any(item.lower() in text for item in files)
    if not named:
        stems = {Path(item).stem.lower() for item in files if Path(item).stem}
        named = any(len(stem) > 2 and stem in text for stem in stems)
    if named:
        probs = {"resolved": 0.9, "unresolved": 0.1}
    elif list(read_files):
        probs = {"resolved": 0.65, "unresolved": 0.35}
    else:
        probs = {"resolved": 0.15, "unresolved": 0.85}
    return IntentDimension("target", probs)


def _change(goal: str) -> IntentDimension:
    text = str(goal or "")
    specified = any(marker in text for marker in CHANGE_MARKERS)
    if specified:
        return IntentDimension("change", {"specified": 0.9, "unspecified": 0.1})
    return IntentDimension("change", {"specified": 0.2, "unspecified": 0.8})


class RuleIntentScorer:
    """规则版打分：基于目标关键词、验证命令、画像信念和已读文件。"""

    name = "rule"

    def score(
        self,
        goal: str,
        test_command: str = "",
        beliefs: Iterable[Any] = (),
        read_files: Iterable[str] = (),
        min_files: int = 2,
        known_files: Iterable[str] = (),
    ) -> IntentState:
        belief_list = list(beliefs)
        files = list(read_files)
        dimensions = {
            "change_kind": _change_kind(goal),
            "target": _target(goal, known_files, files),
            "change": _change(goal),
            "verification": _verification(test_command),
            "scope": _scope(goal, belief_list),
        }
        evidence = [f"belief:{getattr(node, 'id', '')}" for node in belief_list]
        return IntentState(dimensions=dimensions, source=self.name, evidence=evidence)


def analyze_intent(
    goal: str,
    test_command: str = "",
    beliefs: Iterable[Any] = (),
    read_files: Iterable[str] = (),
    min_files: int = 2,
    known_files: Iterable[str] = (),
) -> IntentState:
    return RuleIntentScorer().score(
        goal, test_command, beliefs, read_files, min_files, known_files
    )
