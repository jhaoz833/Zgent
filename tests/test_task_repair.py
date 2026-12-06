from __future__ import annotations

import asyncio

from zgent.tasks.engine import TaskEngine
from zgent.tasks.gateway import ToolGateway
from zgent.tasks.models import Plan, TaskSpec, TaskStatus
from zgent.tasks.store import TaskStore
from zgent.tools.base import ToolRegistry


class _Provider:
    name = "stub"

    async def stream(self, messages, tools):
        if False:
            yield None


class _Template:
    artifact_name = "report.md"

    def check(self, task, report):
        return [
            {
                "name": "fixed",
                "passed": "fixed" in report,
                "detail": "已修复" if "fixed" in report else "仍是草稿",
            }
        ]


class _StubEngine(TaskEngine):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.repair_calls = 0

    async def _plan(self, task):
        task.plan = Plan(steps=[])

    async def _execute(self, task, deadline):
        return True

    async def _write(self, task):
        return "draft"

    async def _repair(self, task, report):
        self.repair_calls += 1
        return "fixed report"


def _run(tmp_path, max_repairs):
    store = TaskStore(tmp_path)
    task = store.create(TaskSpec(goal="测试修复", max_repairs=max_repairs))
    engine = _StubEngine(
        provider=_Provider(),
        gateway=ToolGateway(ToolRegistry()),
        store=store,
        template=_Template(),
    )
    return asyncio.run(engine.run(task)), engine


def test_task_engine_repairs_and_reverifies(tmp_path):
    task, engine = _run(tmp_path, max_repairs=1)
    assert task.status == TaskStatus.SUCCEEDED
    assert engine.repair_calls == 1
    assert [item["stage"] for item in task.verification_history] == ["initial", "repair_1"]
    assert task.acceptance[0]["passed"] is True


def test_task_engine_fails_when_repair_budget_is_zero(tmp_path):
    task, engine = _run(tmp_path, max_repairs=0)
    assert task.status == TaskStatus.FAILED
    assert engine.repair_calls == 0
    assert len(task.verification_history) == 1
    assert "验收未通过" in task.error
