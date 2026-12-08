from __future__ import annotations

import asyncio
import inspect
import json
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from ..types import ToolCall
from .base import ToolRegistry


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
    # 搜索和抓网页内部已经有多源降级与超时预算，网关层不再重复重试，
    # 否则被墙时会变成 3 × 25 秒的长等待。
    "fetch": ToolPolicy(timeout=25.0, output_limit=6000, max_attempts=1, retryable=False),
    "web_search": ToolPolicy(timeout=25.0, output_limit=6000, max_attempts=1, retryable=False),
    "list_files": ToolPolicy(timeout=10.0, max_attempts=1, retryable=False),
    "read_file": ToolPolicy(timeout=15.0, max_attempts=1, retryable=False),
    "search_files": ToolPolicy(timeout=30.0, max_attempts=1, retryable=False),
    "write_file": ToolPolicy(
        risk="medium", side_effect=True, timeout=15.0, max_attempts=1, retryable=False
    ),
    "edit_file": ToolPolicy(
        risk="medium", side_effect=True, timeout=15.0, max_attempts=1, retryable=False
    ),
    "create_directory": ToolPolicy(
        risk="medium", side_effect=True, timeout=15.0, max_attempts=1, retryable=False
    ),
    "run_command": ToolPolicy(
        risk="high",
        requires_approval=True,
        side_effect=True,
        timeout=310.0,
        output_limit=12000,
        max_attempts=1,
        retryable=False,
    ),
    "todo_write": ToolPolicy(timeout=5.0, max_attempts=1, retryable=False),
    "todo_update": ToolPolicy(timeout=5.0, max_attempts=1, retryable=False),
}


@dataclass
class ToolOutcome:
    ok: bool
    output: str = ""
    error: str = ""
    attempts: int = 0
    duration: float = 0.0


Approver = Callable[[str, dict[str, Any]], bool | Awaitable[bool]]


class ToolGateway:
    """所有工具调用的唯一入口：统一做白名单、审批、超时、重试和截断。

    权限模式（对应输入区的「智能授权」）：

    - ``ask``：所有需要审批的工具都问人（传统做法）
    - ``smart``：只读操作直接放行，写文件 / 跑命令仍需确认
    - ``auto``：全部放行
    - ``readonly``：有副作用的工具直接禁用，连问都不问
    """

    def __init__(
        self,
        registry: ToolRegistry,
        policies: dict[str, ToolPolicy] | None = None,
        approver: Approver | None = None,
        approval_mode: str = "ask",
        read_only: bool = False,
    ) -> None:
        self.registry = registry
        self.policies = dict(DEFAULT_POLICIES)
        if policies:
            self.policies.update(policies)
        self.approver = approver
        self.approval_mode = approval_mode
        self.read_only = read_only

    def policy(self, name: str) -> ToolPolicy:
        return self.policies.get(name, ToolPolicy())

    def needs_approval(self, policy: ToolPolicy) -> bool:
        """按权限模式判断这一次要不要问人。"""
        mode = self.approval_mode
        if mode == "auto":
            return False
        if mode == "smart":
            # 智能授权：只有高风险才打断用户，中风险的写操作仍需确认。
            return policy.risk == "high"
        return policy.requires_approval


    def describe(self) -> list[dict[str, Any]]:
        """给前端展示用的工具清单：名称、说明、风险等级与是否需要审批。"""
        rows: list[dict[str, Any]] = []
        for tool in self.registry.tools():
            policy = self.policy(tool.name)
            rows.append({
                "name": tool.name,
                "description": tool.description,
                "risk": policy.risk,
                "requires_approval": policy.requires_approval,
                "side_effect": policy.side_effect,
            })
        return rows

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

        if self.read_only and policy.side_effect:
            return ToolOutcome(
                False,
                error=f"当前是只读模式，工具 {name} 不可用",
                duration=time.time() - started,
            )

        if policy.requires_approval and self.needs_approval(policy):
            approved = False
            if self.approver is not None:
                decision = self.approver(name, args)
                if inspect.isawaitable(decision):
                    decision = await decision
                approved = bool(decision)
            if not approved:
                return ToolOutcome(False, error=f"工具 {name} 未获批准", duration=time.time() - started)

        last_error = ""
        attempt = 0
        for attempt in range(1, max(1, policy.max_attempts) + 1):
            try:
                raw = await asyncio.wait_for(self.registry.execute(name, args), timeout=policy.timeout)
                text = raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False, default=str)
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

    async def invoke_call(self, call: ToolCall, allowed: list[str] | None = None) -> str:
        try:
            arguments = json.loads(call.arguments or "{}")
            if not isinstance(arguments, dict):
                raise ValueError("参数必须是 JSON 对象")
        except Exception as exc:
            return f"错误：工具参数解析失败（{exc}）。请传入合法 JSON 对象。"
        outcome = await self.invoke(call.name, arguments, allowed=allowed)
        return outcome.output if outcome.ok else f"错误：{outcome.error}"
