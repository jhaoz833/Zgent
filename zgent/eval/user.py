"""评测用模拟用户：只在被问到时透露信息，答案来自任务标注而不是模型猜测。"""

from __future__ import annotations

from dataclasses import dataclass

from ..profile.intent import VERIFICATION_QUESTION
from .dual import fixture_by_id
from .tasks import EvalTask


@dataclass
class SimulatedUser:
    """可复现的模拟用户。

    当前只支持 cooperative 画像：知道自己想改什么、也知道怎么验证，
    但不会主动透露，必须由 Agent 发起澄清才会回答。
    """

    task: EvalTask
    persona: str = "cooperative"

    @property
    def verification_question(self) -> str:
        return VERIFICATION_QUESTION

    def answer(self, dimension: str) -> str:
        if dimension == "verification":
            return self.task.test
        if dimension in {"intent", "change"}:
            return self._intent_answer()
        if dimension == "target":
            return self.task.expect_files[0] if self.task.expect_files else ""
        return ""

    def _intent_answer(self) -> str:
        """双意图任务按运行级 expected_intent 返回对应隐藏意图。"""
        task = self.task
        if task.dual_id:
            fixture = fixture_by_id(task.dual_id)
            if task.expected_intent == "A":
                return fixture.intent_a
            if task.expected_intent == "B":
                return fixture.intent_b
            raise ValueError(f"双意图任务缺少运行级 expected_intent：{task.id}")
        return task.intent
