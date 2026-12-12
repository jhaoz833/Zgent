"""任务墙钟预算的回归测试。

引擎此前只在步骤之间比较 deadline，单次模型调用仍可跑满 call_timeout，
导致任务总时长明显越过 max_seconds。现在 `_ask` 会把超时收紧到剩余预算。
"""

from __future__ import annotations

import asyncio
import time

import pytest

from zgent.tasks.engine import TaskEngine
from zgent.tasks.gateway import ToolGateway
from zgent.tasks.store import TaskStore
from zgent.tools.base import ToolRegistry


class _SilentProvider:
    name = "stub"

    async def stream(self, messages, tools):
        if False:  # pragma: no cover - 只用于满足异步生成器协议
            yield None


def _engine(tmp_path) -> TaskEngine:
    return TaskEngine(
        provider=_SilentProvider(),
        gateway=ToolGateway(ToolRegistry()),
        store=TaskStore(tmp_path),
    )


def test_ask_fails_fast_when_budget_already_spent(tmp_path):
    engine = _engine(tmp_path)
    engine.deadline = time.time() - 1

    with pytest.raises(TimeoutError):
        asyncio.run(engine._ask("system", "user"))


def test_ask_uses_call_timeout_without_deadline(tmp_path):
    engine = _engine(tmp_path)
    assert engine.deadline == 0.0

    # deadline 未设置时不收紧，正常返回（stub 不产出任何内容）。
    assert asyncio.run(engine._ask("system", "user")) == ""
