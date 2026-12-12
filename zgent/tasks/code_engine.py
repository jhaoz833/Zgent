from __future__ import annotations

import asyncio
import json
import time
from typing import TYPE_CHECKING, Any

from ..intent import analyze_intent
from ..providers.base import Provider
from ..types import Message, ToolCall
from ..workspace import Workspace, build_repo_map
from .code import (
    CODE_EXECUTOR,
    CODE_SYSTEM,
    SUBMIT_TEXT_INSTRUCTION,
    SUBMIT_TOOL_INSTRUCTION,
    CodeTemplate,
    build_code_input,
    build_executor_input,
    item_file,
)
from .engine import EventHandler, TaskEngine
from .gateway import ToolGateway, ToolOutcome
from .models import Plan, Step, StepStatus, Task
from .patch import (
    PatchError,
    apply_edits,
    changed_paths,
    parse_edits,
    parse_search_replace,
    render_unified_diff,
)
from .sandbox import ExecResult, LocalSandbox, Sandbox
from .store import TaskStore

if TYPE_CHECKING:
    from ..profile.store import ProfileStore

SUBMIT_PLAN_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "submit_plan",
        "description": "提交最终的代码修改计划",
        "parameters": {
            "type": "object",
            "properties": {
                "summary": {"type": "string", "description": "仓库理解摘要"},
                "findings": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "file": {"type": "string"},
                            "issue": {"type": "string"},
                            "evidence": {"type": "string"},
                        },
                        "required": ["file", "issue"],
                    },
                },
                "changes": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "file": {"type": "string"},
                            "description": {"type": "string"},
                            "verification": {"type": "string"},
                        },
                        "required": ["file", "description"],
                    },
                },
                "risks": {"type": "array", "items": {"type": "string"}},
                "open_questions": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["summary", "changes"],
        },
    },
}


def parse_proposal(text: str) -> dict[str, Any] | None:
    if not text:
        return None
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


class CodeTaskEngine(TaskEngine):
    """代码任务闭环：仓库快照 → 只读调查 → 结构化计划 → 补丁执行 → 沙箱验证 → 交付 diff。

    只读模式下不写入任何文件；任务声明 write_files 时才进入执行阶段。
    """

    def __init__(
        self,
        provider: Provider,
        gateway: ToolGateway,
        store: TaskStore,
        workspace: Workspace,
        template: CodeTemplate,
        on_event: EventHandler | None = None,
        max_reads: int = 10,
        context_chars: int = 12000,
        flat_plan: bool = False,
        call_timeout: float = 180.0,
        sandbox: Sandbox | None = None,
        test_timeout: float = 180.0,
        max_attempts: int = 3,
        profile: "ProfileStore | None" = None,
    ) -> None:
        super().__init__(provider, gateway, store, template, on_event, profile)
        self.workspace = workspace
        self.template = template
        self.max_reads = max_reads
        self.context_chars = max(3000, context_chars)
        self.flat_plan = flat_plan
        self.call_timeout = max(10.0, call_timeout)
        self.sandbox = sandbox or LocalSandbox()
        self.test_timeout = max(10.0, test_timeout)
        self.max_attempts = max(1, max_attempts)
        self.before_fingerprint = ""
        self.last_diff = ""

    async def _plan(self, task: Task) -> None:
        task.investigation = []
        task.proposal = {}

        instruction = SUBMIT_TEXT_INSTRUCTION if self.flat_plan else SUBMIT_TOOL_INSTRUCTION
        system = CODE_SYSTEM.format(max_reads=self.max_reads, submit_instruction=instruction)
        test_command = ""
        for constraint in task.spec.constraints:
            if constraint.startswith("验证命令："):
                test_command = constraint.split("：", 1)[1]

        beliefs = self.profile.beliefs() if self.profile is not None else []
        known_files = list(self.workspace.digests())
        state = analyze_intent(
            task.spec.goal,
            test_command,
            beliefs,
            read_files=(),
            min_files=task.spec.min_files,
            known_files=known_files,
        )
        task.intent = {
            "state": state.to_dict(),
            "history": [{"stage": "pre_plan", "state": state.to_dict(), "ts": time.time()}],
        }
        self.store.save(task)
        self._emit(
            task,
            "intent_analyzed",
            stage="pre_plan",
            entropy=round(state.overall(), 3),
            change_kind=state.top_of("change_kind"),
            verification=state.top_of("verification"),
        )

        user = build_code_input(
            task,
            build_repo_map(self.workspace, max_entries=100, preview_chars=700),
            test_command,
            intent_block=state.as_prompt_block(),
        )

        messages = [
            Message(role="system", content=system),
            Message(role="user", content=user),
        ]
        schemas = self.gateway.registry.schemas()
        if not self.flat_plan:
            schemas = schemas + [SUBMIT_PLAN_SCHEMA]

        steps: list[Step] = []
        proposal: dict[str, Any] | None = None
        calls_made = 0
        rejections = 0

        def read_files() -> set[str]:
            return {
                item_file(step.args)
                for step in steps
                if step.tool == "read_file" and not step.error
            }

        while calls_made <= self.max_reads:
            if time.time() > self.deadline:
                raise TimeoutError("调查阶段超出时间预算")

            messages = self._compact(messages)
            try:
                text, calls = await self._collect(messages, schemas)
            except asyncio.TimeoutError:
                raise TimeoutError(f"单次模型调用超过 {self.call_timeout:.0f}s，已中止") from None
            messages.append(Message(role="assistant", content=text, tool_calls=calls))

            if not calls:
                candidate = parse_proposal(text)
                if candidate is not None:
                    problem = self._validate_proposal(candidate, read_files())
                    if problem is None:
                        proposal = candidate
                        break
                    rejections += 1
                    if rejections >= 2:
                        raise RuntimeError(f"计划校验失败：{problem}")
                    messages.append(
                        Message(
                            role="user",
                            content=f"计划未通过校验：{problem}。请修正后重新输出完整 JSON。",
                        )
                    )
                    continue
                messages.append(
                    Message(
                        role="user",
                        content=(
                            "请直接输出计划 JSON。"
                            if self.flat_plan
                            else "请继续使用只读工具调查，或调用 submit_plan 提交计划。"
                        ),
                    )
                )
                continue

            submitted = False
            for call in calls:
                if call.name == "submit_plan":
                    candidate = parse_proposal(call.arguments)
                    if candidate is not None:
                        problem = self._validate_proposal(candidate, read_files())
                        if problem is None:
                            proposal = candidate
                            submitted = True
                            break
                    else:
                        problem = "不是合法 JSON 对象"
                    rejections += 1
                    if rejections >= 2:
                        raise RuntimeError(f"计划校验失败：{problem}")
                    messages.append(
                        Message(
                            role="tool",
                            tool_call_id=call.id,
                            name="submit_plan",
                            content=f"计划未通过校验：{problem}。请修正后重新调用 submit_plan。",
                        )
                    )
                    continue
                if calls_made >= self.max_reads:
                    raise RuntimeError(f"调查达到上限 {self.max_reads} 次仍未提交计划")
                step = await self._investigate(task, call, len(steps) + 1)
                steps.append(step)
                messages.append(
                    Message(
                        role="tool",
                        content=(step.result or step.error)[:1800],
                        tool_call_id=call.id,
                        name=call.name,
                    )
                )
                calls_made += 1
            if submitted:
                break

        if not proposal:
            raise RuntimeError(f"调查达到上限 {self.max_reads} 次仍未提交计划")

        observed = sorted(read_files())
        updated = analyze_intent(
            task.spec.goal,
            self._test_command(task),
            beliefs,
            observed,
            task.spec.min_files,
            known_files,
        )
        history = list((task.intent or {}).get("history") or [])
        history.append(
            {
                "stage": "post_investigation",
                "state": updated.to_dict(),
                "read_files": observed,
                "ts": time.time(),
            }
        )
        task.intent = {"state": updated.to_dict(), "history": history}
        self._emit(
            task,
            "intent_updated",
            stage="post_investigation",
            entropy=round(updated.overall(), 3),
            read_files=len(observed),
        )

        task.proposal = proposal
        task.plan = Plan(steps=steps, rationale=str(proposal.get("summary") or ""))
        self.store.save(task)
        self._emit(
            task,
            "proposal_submitted",
            changes=len(proposal.get("changes") or []),
            findings=len(proposal.get("findings") or []),
        )

    async def _collect(
        self, messages: list[Message], schemas: list[dict[str, Any]]
    ) -> tuple[str, list[ToolCall]]:
        text_parts: list[str] = []
        calls: list[ToolCall] = []

        async def consume() -> None:
            nonlocal calls
            async for chunk in self.provider.stream(messages, schemas):
                if chunk.text:
                    text_parts.append(chunk.text)
                if chunk.tool_calls:
                    calls = chunk.tool_calls

        # 与 research 引擎一致：把单次调用超时收紧到任务剩余墙钟预算，
        # 否则一次卡住的流会让总时长越过 deadline。
        timeout = self.call_timeout
        if self.deadline:
            remaining = self.deadline - time.time()
            if remaining <= 0:
                raise TimeoutError("超出时间预算")
            timeout = min(timeout, remaining)

        await asyncio.wait_for(consume(), timeout=timeout)
        return "".join(text_parts), calls

    def _compact(self, messages: list[Message]) -> list[Message]:
        """按字符预算压缩历史：优先压旧工具结果，保留最近两条与仓库地图。

        只改内容、不删消息，避免 tool 消息失去对应的 assistant tool_call。
        """
        budget = self.context_chars
        total = sum(len(message.content) for message in messages)
        if total <= budget:
            return messages

        tool_indexes = [index for index, message in enumerate(messages) if message.role == "tool"]
        for index in tool_indexes[:-2]:
            if total <= budget:
                break
            message = messages[index]
            if len(message.content) > 240:
                removed = len(message.content) - 240
                messages[index] = Message(
                    role="tool",
                    content=message.content[:240] + "…（已压缩）",
                    tool_call_id=message.tool_call_id,
                    name=message.name,
                )
                total -= removed

        if total > budget:
            for index in tool_indexes[-2:]:
                message = messages[index]
                if len(message.content) > 800:
                    removed = len(message.content) - 800
                    messages[index] = Message(
                        role="tool",
                        content=message.content[:800] + "…（已压缩）",
                        tool_call_id=message.tool_call_id,
                        name=message.name,
                    )
                    total -= removed

        if total > budget and len(messages) > 1:
            user = messages[1]
            keep = max(2000, budget - 3000)
            if len(user.content) > keep:
                messages[1] = Message(
                    role="user",
                    content=user.content[:keep] + "\n…（仓库地图已截断）",
                )
        return messages

    async def _investigate(self, task: Task, call: ToolCall, index: int) -> Step:
        started = time.time()
        try:
            args = json.loads(call.arguments or "{}")
            if not isinstance(args, dict):
                raise ValueError("参数必须是 JSON 对象")
            outcome = await self.gateway.invoke(call.name, args, allowed=task.spec.allowed_tools)
        except Exception as exc:
            args = {}
            outcome = ToolOutcome(False, error=f"{type(exc).__name__}: {exc}")

        duration = round(time.time() - started, 3)
        record = {
            "id": f"r{index}",
            "tool": call.name,
            "args": args,
            "ok": outcome.ok,
            "duration": duration,
            "output": outcome.output[:600],
            "error": outcome.error,
        }
        task.investigation.append(record)
        if outcome.ok:
            task.evidence.append(
                {
                    "step_id": record["id"],
                    "kind": "tool",
                    "source": call.name,
                    "text": outcome.output[:4000],
                    "args": args,
                    "ts": time.time(),
                }
            )
        self.store.save(task)
        self._emit(
            task,
            "investigation_step",
            id=record["id"],
            tool=call.name,
            args=args,
            ok=outcome.ok,
            duration=duration,
        )

        return Step(
            id=record["id"],
            goal=f"{call.name} {json.dumps(args, ensure_ascii=False)[:80]}",
            kind="tool",
            tool=call.name,
            args=args,
            status=StepStatus.SUCCEEDED,
            attempts=outcome.attempts,
            result=outcome.output[:2000],
            error=outcome.error,
            started_at=started,
            finished_at=time.time(),
        )

    def _validate_proposal(self, proposal: dict[str, Any], read_files: set[str]) -> str | None:
        changes = proposal.get("changes")
        if not isinstance(changes, list) or not changes:
            return "修改方案为空"
        missing: list[str] = []
        unread: list[str] = []
        for change in changes:
            if not isinstance(change, dict):
                continue
            file = item_file(change)
            change["file"] = file
            if not file:
                missing.append("(空路径)")
                continue
            try:
                target = self.workspace._safe(file)
            except PermissionError:
                missing.append(file)
                continue
            if not target.is_file():
                missing.append(file)
                continue
            if file not in read_files:
                unread.append(file)
        for finding in proposal.get("findings") or []:
            if isinstance(finding, dict):
                finding["file"] = item_file(finding)
        if missing:
            return "以下文件不存在：" + ", ".join(missing[:5])
        if unread:
            return (
                "以下文件尚未真实读取："
                + ", ".join(unread[:5])
                + "。请先 read_file 读取内容，再提交计划，不要凭猜测填写。"
            )
        return None

    async def _execute(self, task: Task, deadline: float) -> bool:
        if not await super()._execute(task, deadline):
            return False
        if not task.spec.write_files:
            return True
        return await self._modify_and_verify(task, deadline)

    def _test_command(self, task: Task) -> str:
        for constraint in task.spec.constraints:
            if constraint.startswith("验证命令："):
                value = constraint.split("：", 1)[1].strip()
                return "" if value in {"", "未指定"} else value
        return ""

    async def _modify_and_verify(self, task: Task, deadline: float) -> bool:
        """执行阶段：模型产出精确替换补丁 → 守卫落盘 → 沙箱跑测试 → 失败有限重试。"""
        test_command = self._test_command(task)
        planned = [
            item_file(item)
            for item in (task.proposal or {}).get("changes") or []
            if isinstance(item, dict)
        ]
        planned = list(dict.fromkeys(item for item in planned if item))
        execution: dict[str, Any] = {
            "sandbox": self.sandbox.describe(),
            "test_command": test_command,
            "attempts": 0,
            "changed_files": [],
            "test_output": "",
            "test_ok": False,
            "test_detail": "未运行验证命令",
            "write_guard_ok": False,
            "write_guard_detail": "未校验",
            "diff_ok": False,
        }
        task.execution = execution
        self.store.save(task)

        if not test_command:
            execution["test_detail"] = "缺少验证命令，无法验证修改"
            return True
        originals = self._read_planned(planned)
        if not originals:
            execution["test_detail"] = "计划文件无法读取"
            return True

        before = self.workspace.digests()
        feedback = ""
        applied_files: list[str] = []

        for attempt in range(1, self.max_attempts + 1):
            if time.time() > deadline:
                execution["test_detail"] = "超出时间预算，未完成验证"
                break
            execution["attempts"] = attempt
            files = self._read_planned(planned, limit=8000)
            try:
                edits = await self._request_edits(task, files, test_command, attempt, feedback)
                applied = apply_edits(self.workspace, edits, set(planned))
            except PatchError as exc:
                feedback = f"补丁未应用：{exc}"
                self._emit(task, "patch_rejected", attempt=attempt, error=str(exc))
                continue

            applied_files = [file for file, _, _ in applied]
            current = self._read_planned(planned)
            self.last_diff = render_unified_diff(originals, current)
            execution["diff_ok"] = bool(self.last_diff.strip())
            execution["changed_files"] = list(applied_files)
            self.store.save(task)
            self._emit(
                task,
                "patch_applied",
                attempt=attempt,
                files=applied_files,
                diff_lines=self.last_diff.count("\n"),
            )

            result = await self.sandbox.run(test_command, self.workspace.root, self.test_timeout)
            execution["test_output"] = result.tail(4000)
            execution["test_ok"] = bool(result.ok)
            execution["test_detail"] = self._test_detail(result)
            self.store.save(task)
            self._emit(
                task,
                "test_run",
                attempt=attempt,
                ok=result.ok,
                code=result.code,
                backend=result.backend,
                duration=result.duration,
                timed_out=result.timed_out,
            )
            if result.ok:
                break
            feedback = f"验证命令失败（退出码 {result.code}）：\n{result.tail(2500)}"

        after = self.workspace.digests()
        allowed = set(planned)
        changed = changed_paths(before, after)
        unexpected = [path for path in changed if path not in allowed]
        execution["changed_files"] = [path for path in changed if path in allowed]
        execution["write_guard_ok"] = not unexpected
        execution["write_guard_detail"] = (
            "改动均在计划范围内" if not unexpected else f"越界改动：{', '.join(unexpected[:5])}"
        )
        self.store.save(task)
        return True

    def _read_planned(self, planned: list[str], limit: int | None = None) -> dict[str, str]:
        """读取计划文件原文：diff 用全文，发给模型的内容按需截断。"""
        files: dict[str, str] = {}
        for path in planned:
            target = self.workspace._safe(path)
            if not target.is_file():
                continue
            text = target.read_text(encoding="utf-8", errors="replace")
            if limit is not None and len(text) > limit:
                text = text[:limit] + "\n…（文件过长已截断）"
            files[path] = text
        return files

    @staticmethod
    def _test_detail(result: ExecResult) -> str:
        if result.timed_out:
            return result.detail or "验证命令超时"
        head = (result.output or "").strip().splitlines()
        summary = head[-1][:120] if head else ""
        return f"退出码 {result.code}" + (f"：{summary}" if summary else "")

    async def _request_edits(
        self,
        task: Task,
        files: dict[str, str],
        test_command: str,
        attempt: int,
        feedback: str,
    ):
        user = build_executor_input(task, files, test_command, attempt, feedback)
        messages = [
            Message(role="system", content=CODE_EXECUTOR),
            Message(role="user", content=user),
        ]
        try:
            text, _calls = await self._collect(messages, [])
        except asyncio.TimeoutError:
            raise TimeoutError(f"执行阶段模型调用超过 {self.call_timeout:.0f}s，已中止") from None

        try:
            if not text.strip():
                raise PatchError("模型没有返回任何内容，请直接输出 SEARCH/REPLACE 块")
            if "<<<<<<< SEARCH" in text:
                default_file = next(iter(files)) if len(files) == 1 else ""
                return parse_search_replace(text, default_file=default_file)
            payload = parse_proposal(text)
            if payload is None:
                raise PatchError("模型输出里既没有 SEARCH/REPLACE 块，也没有合法 JSON 编辑集")
            return parse_edits(payload)
        except PatchError:
            self._emit(task, "executor_raw", attempt=attempt, head=text[:400])
            raise

    async def _write(self, task: Task) -> str:
        if task.spec.write_files:
            if self.last_diff:
                task.execution["diff_artifact"] = self.store.artifact(
                    task, "changes.patch", self.last_diff
                )
            if task.execution.get("test_output"):
                self.store.artifact(task, "test_output.txt", task.execution["test_output"])
            self.store.save(task)
            self._emit(
                task,
                "write_guard",
                ok=task.execution.get("write_guard_ok"),
                detail=task.execution.get("write_guard_detail"),
                files=task.execution.get("changed_files"),
            )
            return self.template.render_plan(task)

        after = self.workspace.fingerprint()
        task.repo["readonly_ok"] = bool(self.before_fingerprint) and after == self.before_fingerprint
        task.repo["snapshot_fingerprint"] = after
        self.store.save(task)
        self._emit(task, "readonly_check", ok=task.repo["readonly_ok"], fingerprint=after[:12])
        return self.template.render_plan(task)

    async def _repair(self, task: Task, report: str) -> str:
        return report
