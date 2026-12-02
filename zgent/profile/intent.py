from __future__ import annotations

from dataclasses import dataclass

VERIFICATION_QUESTION = "用哪个命令验证这次修改？（例如 python -m pytest -q）"


@dataclass
class Clarification:
    dimension: str
    question: str
    reason: str


def needs_clarification(
    goal: str,
    test_command: str,
    write_files: bool,
) -> Clarification | None:
    """当前只处理会直接卡住闭环的歧义：有执行阶段但没有验证命令。

    后续接入 UAC 时，这里替换为「不确定性 × 猜错代价」的决策，
    而不是继续堆规则。
    """
    if write_files and not test_command.strip():
        return Clarification(
            dimension="verification",
            question=VERIFICATION_QUESTION,
            reason="缺少验证命令，无法判断修改是否完成",
        )
    return None
