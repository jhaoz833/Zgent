from __future__ import annotations

import asyncio
import json
import time
from typing import TYPE_CHECKING, Any, Callable

from ..providers.base import Provider
from ..types import Message
from .gateway import ToolGateway
from .models import Plan, Step, StepStatus, Task, TaskStatus
from .prompts import (
    PLANNER_SYSTEM,
    REPAIR_SYSTEM,
    WORKER_SYSTEM,
    WRITER_SYSTEM,
    build_planner_input,
    build_repair_input,
    build_worker_input,
    build_writer_input,
)
from .research import ResearchTemplate
from .store import TaskStore

if TYPE_CHECKING:
    from ..profile.store import ProfileStore

EventHandler = Callable[[dict[str, Any]], None]


def parse_plan(text: str) -> Plan | None:
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None
    raw_steps = data.get("steps")
    if not isinstance(raw_steps, list) or not raw_steps:
        return None

    steps: list[Step] = []
    for index, raw in enumerate(raw_steps, 1):
        if not isinstance(raw, dict):
            return None
        tool = str(raw.get("tool") or "")
        kind = str(raw.get("kind") or ("tool" if tool else "think"))
        if kind not in {"tool", "think"}:
            kind = "tool" if tool else "think"
        depends = raw.get("depends_on")
        steps.append(
            Step(
                id=str(raw.get("id") or f"s{index}"),
                goal=str(raw.get("goal") or "").strip(),
                kind=kind,
                tool=tool if kind == "tool" else "",
                args=raw.get("args") if isinstance(raw.get("args"), dict) else {},
                depends_on=[str(item) for item in depends] if isinstance(depends, list) else [],
                expected=str(raw.get("expected") or ""),
            )
        )
    return Plan(steps=steps, rationale=str(data.get("rationale") or ""))


class TaskEngine:
    def __init__(
        self,
        provider: Provider,
        gateway: ToolGateway,
        store: TaskStore,
        template: ResearchTemplate | None = None,
        on_event: EventHandler | None = None,
        profile: "ProfileStore | None" = None,
    ) -> None:
        self.provider = provider
        self.gateway = gateway
        self.store = store
        self.template = template or ResearchTemplate()
        self.on_event = on_event
        self.profile = profile
        self.deadline = 0.0
        self.call_timeout = 240.0

    def _update_profile(self, task: Task) -> None:
        """任务进入终态后自动更新用户模型：先记证据，再做确定性推断。"""
        if self.profile is None:
            return
        from ..profile.model import infer
        from ..profile.signals import record_task_evidence

        record_task_evidence(self.profile, task, session=task.spec.session_id)
        infer(self.profile)

    def _emit(self, task: Task, event_type: str, **data: Any) -> None:
        event = self.store.trace(task, event_type, data)
        if self.on_event:
            self.on_event(event)

    async def _ask(self, system: str, user: str) -> str:
        messages = [Message(role="system", content=system), Message(role="user", content=user)]

        async def consume() -> list[str]:
            parts: list[str] = []
            async for chunk in self.provider.stream(messages, []):
                if chunk.text:
                    parts.append(chunk.text)
            return parts

        # 单次调用超时不能越过任务的整体墙钟预算：此前只在步骤之间检查
        # deadline，一次卡住的模型流仍可再跑满 call_timeout，任务总时长
        # 远超 max_seconds。这里按剩余预算收紧，预算耗尽立即中断。
        timeout = self.call_timeout
        if self.deadline:
            remaining = self.deadline - time.time()
            if remaining <= 0:
                raise TimeoutError("超出时间预算")
            timeout = min(timeout, remaining)

        parts = await asyncio.wait_for(consume(), timeout=timeout)
        return "".join(parts).strip()

    async def run(self, task: Task, resume: bool = False) -> Task:
        if task.status == TaskStatus.SUCCEEDED:
            return task

        if resume and task.plan:
            for step in task.plan.steps:
                if step.status in {StepStatus.FAILED, StepStatus.RUNNING}:
                    step.status = StepStatus.PENDING
                    step.error = ""
                    step.result = ""
            task.error = ""

        task.status = TaskStatus.PLANNING
        self.store.save(task)
        self._emit(task, "task_started", goal=task.spec.goal, resume=resume)
        deadline = time.time() + task.spec.max_seconds
        self.deadline = deadline
        artifact_name = getattr(self.template, "artifact_name", "report.md")

        try:
            if task.plan is None:
                await self._plan(task)

            task.status = TaskStatus.RUNNING
            self.store.save(task)
            self._emit(
                task,
                "plan_created",
                rationale=task.plan.rationale if task.plan else "",
                steps=[
                    {"id": step.id, "goal": step.goal, "kind": step.kind, "tool": step.tool}
                    for step in (task.plan.steps if task.plan else [])
                ],
            )

            if not await self._execute(task, deadline):
                return task

            report = await self._write(task)
            task.status = TaskStatus.VERIFYING
            max_repairs = max(0, task.spec.max_repairs)
            for attempt in range(max_repairs + 1):
                task.acceptance = self.template.check(task, report)
                task.verification_history.append(
                    {
                        "stage": "initial" if attempt == 0 else f"repair_{attempt}",
                        "checks": task.acceptance,
                        "ts": time.time(),
                    }
                )
                self.store.save(task)
                passed = all(item["passed"] for item in task.acceptance)
                self._emit(
                    task,
                    "verification_passed" if passed else "verification_failed",
                    attempt=attempt,
                    checks=task.acceptance,
                )
                if passed or attempt >= max_repairs:
                    break
                task.status = TaskStatus.REPAIRING
                self.store.save(task)
                self._emit(task, "repair_started", attempt=attempt + 1, max_repairs=max_repairs)
                report = await self._repair(task, report)
                self._emit(task, "repair_finished", attempt=attempt + 1)

            if not all(item["passed"] for item in task.acceptance):
                task.status = TaskStatus.FAILED
                task.error = "验收未通过：" + "；".join(
                    item["detail"] for item in task.acceptance if not item["passed"]
                )
                self.store.artifact(task, artifact_name, report)
                if task.sources:
                    self.store.artifact(
                        task, "sources.json", json.dumps(task.sources, ensure_ascii=False, indent=2)
                    )
                self.store.save(task)
                self._emit(task, "task_finished", status=task.status.value, reason=task.error)
                return task

            self.store.artifact(task, artifact_name, report)
            if task.sources:
                self.store.artifact(
                    task, "sources.json", json.dumps(task.sources, ensure_ascii=False, indent=2)
                )
            task.status = TaskStatus.SUCCEEDED
            self.store.save(task)
            self._emit(task, "task_finished", status=task.status.value, artifacts=task.artifacts)
        except asyncio.CancelledError:
            task.status = TaskStatus.CANCELLED
            self.store.save(task)
            self._emit(task, "task_finished", status=task.status.value, reason="用户中断")
            raise
        except Exception as exc:
            task.status = TaskStatus.FAILED
            task.error = f"{type(exc).__name__}: {exc}"
            self.store.save(task)
            self._emit(task, "task_finished", status=task.status.value, reason=task.error)
        finally:
            if task.status in {TaskStatus.SUCCEEDED, TaskStatus.FAILED, TaskStatus.CANCELLED}:
                self._update_profile(task)

        return task

    async def _plan(self, task: Task) -> None:
        tools = ", ".join(task.spec.allowed_tools)
        system = PLANNER_SYSTEM.format(
            max_steps=task.spec.max_steps,
            tools=tools,
            min_sources=task.spec.min_sources,
        )
        user = build_planner_input(task)
        last_error = ""

        for _ in range(2):
            try:
                text = await self._ask(system, user)
            except Exception as exc:
                last_error = f"规划调用失败：{exc}"
                continue
            plan = parse_plan(text)
            if plan is None:
                last_error = "规划输出不是合法 JSON"
                continue
            problem = self.template.validate_plan(plan, task.spec)
            if problem:
                last_error = problem
                continue
            task.plan = plan
            return

        task.plan = self.template.fallback_plan(task.spec)
        self._emit(task, "plan_fallback", reason=last_error or "规划失败")

    async def _execute(self, task: Task, deadline: float) -> bool:
        if task.plan is None:
            return self._fail(task, "没有可执行的计划")

        executed = 0
        index = 0
        while index < len(task.plan.steps):
            step = task.plan.steps[index]
            index += 1

            if step.status == StepStatus.SUCCEEDED:
                continue
            if time.time() > deadline:
                return self._fail(task, "超出时间预算")
            if executed >= task.spec.max_steps:
                return self._fail(task, f"超出步数预算 {task.spec.max_steps}")

            if not await self._run_step(task, step):
                return False

            executed += 1
            extras = self.template.next_steps(task, step)
            if extras:
                task.plan.steps[index:index] = extras
                self.store.save(task)
                self._emit(
                    task,
                    "plan_expanded",
                    added=[{"id": item.id, "tool": item.tool} for item in extras],
                )
        return True

    async def _run_step(self, task: Task, step: Step) -> bool:
        step.status = StepStatus.RUNNING
        step.started_at = time.time()
        self.store.save(task)
        self._emit(task, "step_started", id=step.id, goal=step.goal, kind=step.kind, tool=step.tool)

        if step.kind == "tool":
            outcome = await self.gateway.invoke(step.tool, step.args, allowed=task.spec.allowed_tools)
            step.attempts = outcome.attempts
            if not outcome.ok:
                step.status = StepStatus.FAILED
                step.error = outcome.error
                step.finished_at = time.time()
                self.store.save(task)
                self._emit(task, "step_failed", id=step.id, error=step.error, attempts=step.attempts)
                return self._fail(task, f"步骤 {step.id} 失败：{step.error}")
            step.result = outcome.output
            for source in self.template.collect_sources(step, outcome.output):
                if all(item["url"] != source["url"] for item in task.sources):
                    task.sources.append(source)
        else:
            step.result = await self._ask(WORKER_SYSTEM, build_worker_input(task, step))

        task.evidence.append(
            {
                "step_id": step.id,
                "kind": step.kind,
                "source": step.tool or "model",
                "text": step.result[:4000],
                "expected": step.expected,
                "ts": time.time(),
            }
        )
        step.status = StepStatus.SUCCEEDED
        step.finished_at = time.time()
        self.store.save(task)
        self._emit(
            task,
            "step_succeeded",
            id=step.id,
            duration=round((step.finished_at or 0) - (step.started_at or 0), 3),
            attempts=step.attempts,
            sources=len(task.sources),
        )
        return True

    def _fail(self, task: Task, reason: str) -> bool:
        task.status = TaskStatus.FAILED
        task.error = reason
        self.store.save(task)
        self._emit(task, "task_finished", status=task.status.value, reason=reason)
        return False

    async def _write(self, task: Task) -> str:
        report = await self._ask(WRITER_SYSTEM, build_writer_input(task))
        if not report:
            raise RuntimeError("模型没有返回报告内容")
        return report

    async def _repair(self, task: Task, report: str) -> str:
        failed = [item for item in task.acceptance if not item["passed"]]
        try:
            fixed = await self._ask(REPAIR_SYSTEM, build_repair_input(task, report, failed))
        except Exception:
            return report
        return fixed or report
