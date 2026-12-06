from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class VerificationSpec:
    """可由代码直接检查的交付要求。"""

    min_chars: int = 0
    required_sections: list[str] = field(default_factory=list)
    forbidden_markers: list[str] = field(default_factory=list)
    required_patterns: list[str] = field(default_factory=list)
    require_json: bool = False

    def validate(self) -> None:
        if self.min_chars < 0:
            raise ValueError("min_chars 不能为负数")


@dataclass
class RunSpec:
    """一次 Agent 运行的任务契约，兼容旧的无规格调用。"""

    goal: str
    constraints: list[str] = field(default_factory=list)
    acceptance: list[str] = field(default_factory=list)
    max_steps: int = 12
    max_seconds: float = 300.0
    max_repairs: int = 1
    allowed_tools: list[str] | None = None
    output_format: str = "markdown"
    verification: VerificationSpec | None = None
    context_tokens: int | None = None
    # 推理档位：影响执行预算，也可能透传给模型服务。
    effort: str = "medium"
    # 权限模式：ask / smart / auto / readonly。
    permission: str = "smart"
    # 计划 / 执行：plan 模式下只读。
    run_mode: str = "act"

    def validate(self) -> None:
        if not self.goal.strip():
            raise ValueError("任务目标不能为空")
        if self.max_steps < 1:
            raise ValueError("max_steps 至少为 1")
        if self.max_seconds <= 0:
            raise ValueError("max_seconds 必须大于 0")
        if self.max_repairs < 0:
            raise ValueError("max_repairs 不能为负数")
        if self.context_tokens is not None and self.context_tokens < 512:
            raise ValueError("context_tokens 至少为 512")
        if self.verification is not None:
            self.verification.validate()
