from __future__ import annotations

import asyncio

from zgent.profile import ProfileStore
from zgent.tasks.engine import TaskEngine
from zgent.tasks.gateway import ToolGateway
from zgent.tasks.models import Plan, TaskSpec, TaskStatus
from zgent.tasks.store import TaskStore
from zgent.tools.base import ToolRegistry


class _Provider:
    name = "stub"

    async def stream(self, messages, tools):
        if False:  # pragma: no cover - 仅为满足异步生成器类型
            yield None


class _Template:
    artifact_name = "report.md"

    def check(self, task, report):
        return [{"name": "ok", "passed": True, "detail": "ok"}]


class _StubEngine(TaskEngine):
    def __init__(self, *, fail: bool = False, **kwargs) -> None:
        super().__init__(**kwargs)
        self.fail = fail

    async def _plan(self, task) -> None:
        task.plan = Plan(steps=[])

    async def _execute(self, task, deadline) -> bool:
        if self.fail:
            task.status = TaskStatus.FAILED
            task.error = "stub 失败"
            self.store.save(task)
            return False
        return True

    async def _write(self, task) -> str:
        return "报告正文"


def _engine(store: TaskStore, profile: ProfileStore | None, *, fail: bool) -> _StubEngine:
    return _StubEngine(
        provider=_Provider(),
        gateway=ToolGateway(ToolRegistry()),
        store=store,
        template=_Template(),
        profile=profile,
        fail=fail,
    )


def test_success_updates_profile_automatically(tmp_path):
    store = TaskStore(tmp_path)
    profile = ProfileStore(tmp_path)
    task = store.create(TaskSpec(goal="修 a", session_id="s1"))

    asyncio.run(_engine(store, profile, fail=False).run(task))

    signals = profile.signals()
    assert [item["name"] for item in signals] == ["task_passed"]
    assert signals[0]["session"] == "s1"


def test_failure_updates_profile_automatically(tmp_path):
    store = TaskStore(tmp_path)
    profile = ProfileStore(tmp_path)
    task = store.create(TaskSpec(goal="修 a"))

    asyncio.run(_engine(store, profile, fail=True).run(task))

    assert [item["name"] for item in profile.signals()] == ["task_failed"]


def test_repeated_failures_produce_inferred_belief(tmp_path):
    store = TaskStore(tmp_path)
    profile = ProfileStore(tmp_path)

    for index in range(2):
        task = store.create(TaskSpec(goal=f"修 {index}"))
        asyncio.run(_engine(store, profile, fail=True).run(task))

    inferred = [node for node in profile.beliefs() if node.source == "inferred"]
    assert any("反复失败" in node.text for node in inferred)


def test_no_profile_writes_nothing(tmp_path):
    store = TaskStore(tmp_path)
    untouched = ProfileStore(tmp_path / "other")
    task = store.create(TaskSpec(goal="修 a"))

    asyncio.run(_engine(store, None, fail=False).run(task))

    assert untouched.count_signals() == 0
    assert untouched.beliefs() == []
