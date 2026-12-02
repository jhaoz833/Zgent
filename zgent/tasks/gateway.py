from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Any, Callable

from ..tools.base import ToolRegistry


@dataclass
class ToolPolicy:
    risk: str = "low"
    requires_approval: bool = False
    retryable: bool = True
    timeout: float = 60.0
    side_effect: bool = False
    output_limit: int = 8000
    max_attempts: int = 3


DEFAULT_POLICIES: dict[str, ToolPolicy] = {
    "now": ToolPolicy(timeout=5.0, max_attempts=1),
    "calc": ToolPolicy(timeout=5.0, max_attempts=1),
    "fetch": ToolPolicy(timeout=30.0, output_limit=6000),
    "web_search": ToolPolicy(timeout=30.0, output_limit=6000),
}


@dataclass
class ToolOutcome:
    ok: bool
    output: str = ""
    error: str = ""
    attempts: int = 0
    duration: float = 0.0


Approver = Callable[[str, dict[str, Any]], bool]


class ToolGateway:
    """所有工具调用的唯一入口：统一做白名单、审批、超时、重试和截断。"""

    def __init__(
        self,
        registry: ToolRegistry,
        policies: dict[str, ToolPolicy] | None = None,
        approver: Approver | None = None,
    ) -> None:
        self.registry = registry
        self.policies = dict(DEFAULT_POLICIES)
        if policies:
            self.policies.update(policies)
        self.approver = approver

    def policy(self, name: str) -> ToolPolicy:
        return self.policies.get(name, ToolPolicy())

    async def invoke(self, name: str, args: dict[str, Any], allowed: list[str] | None = None) -> ToolOutcome:
        started = time.time()
        policy = self.policy(name)

        if allowed is not None and name not in allowed:
            return ToolOutcome(False, error=f"工具 {name} 不在任务允许列表内", duration=time.time() - started)

        if name not in self.registry.names():
            return ToolOutcome(False, error=f"工具 {name} 不存在", duration=time.time() - started)

        arguments, problem = self.registry.normalize_arguments(name, args)
        if problem:
            return ToolOutcome(False, error=f"参数校验失败：{problem}", duration=time.time() - started)
        args = arguments

        if policy.requires_approval:
            approved = False
            if self.approver is not None:
                approved = bool(await asyncio.to_thread(self.approver, name, args))
            if not approved:
                return ToolOutcome(False, error=f"工具 {name} 未获批准", duration=time.time() - started)

        last_error = ""
        for attempt in range(1, max(1, policy.max_attempts) + 1):
            try:
                raw = await asyncio.wait_for(self.registry.execute(name, args), timeout=policy.timeout)
                text = raw if isinstance(raw, str) else str(raw)
                if len(text) > policy.output_limit:
                    text = text[: policy.output_limit] + "\n...[输出已截断]"
                return ToolOutcome(True, output=text, attempts=attempt, duration=time.time() - started)
            except asyncio.TimeoutError:
                last_error = f"超时（{policy.timeout:.0f}s）"
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {exc}"

            if not policy.retryable or attempt >= max(1, policy.max_attempts):
                break
            await asyncio.sleep(min(2 ** (attempt - 1), 4))

        return ToolOutcome(False, error=last_error, attempts=attempt, duration=time.time() - started)
