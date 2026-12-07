from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from ..config import Config, default_app_dir
from ..providers.openai_compat import OpenAICompatProvider
from ..tools.builtin import build_tools
from ..tools.search import register_search
from .engine import TaskEngine
from .gateway import ToolGateway
from .models import Task, TaskStatus
from .research import ResearchTemplate
from .scripted import ScriptedProvider, build_offline_registry
from .store import TaskStore


def _approver(name: str, args: dict) -> bool:
    print(f"\n需要审批：{name} {json.dumps(args, ensure_ascii=False)}")
    try:
        answer = input("允许执行？[y/N] ")
    except EOFError:
        return False
    return answer.strip().lower() in {"y", "yes"}


def _on_event(event: dict) -> None:
    kind = event["type"]
    data = event.get("data", {})

    if kind == "plan_created":
        print("\n计划：")
        for index, step in enumerate(data.get("steps", []), 1):
            tool = step.get("tool") or "think"
            print(f"  {index}. [{tool}] {step.get('goal', '')}")
        if data.get("rationale"):
            print(f"  思路：{data['rationale']}")
    elif kind == "plan_fallback":
        print(f"  ! 规划降级：{data.get('reason', '')}")
    elif kind == "plan_expanded":
        added = "、".join(item["id"] for item in data.get("added", []))
        print(f"  · 根据搜索结果补充抓取步骤：{added}")
    elif kind == "step_started":
        tool = data.get("tool") or "think"
        print(f"\n  [{data.get('id')}] {data.get('goal', '')}  ({tool})")
    elif kind == "step_succeeded":
        attempts = data.get("attempts", 0)
        extra = f" · 尝试 {attempts} 次" if attempts > 1 else ""
        print(f"      完成 {data.get('duration', 0)}s · 来源 {data.get('sources', 0)} 个{extra}")
    elif kind == "step_failed":
        print(f"      失败：{data.get('error', '')}")
    elif kind == "verification_passed":
        print(f"  · 验收通过（第 {data.get('attempt', 0) + 1} 轮）")
    elif kind == "verification_failed":
        print(f"  ! 验收未通过（第 {data.get('attempt', 0) + 1} 轮）")
        for check in data.get("checks", []):
            if not check.get("passed"):
                print(f"    - {check.get('name')}: {check.get('detail', '')}")
    elif kind == "repair_started":
        print(f"  · 开始修复 {data.get('attempt')}/{data.get('max_repairs')}")


def _print_result(task: Task, store: TaskStore) -> None:
    print("\n" + "=" * 58)
    print(f"状态：{task.status.value}")
    if task.error:
        print(f"原因：{task.error}")

    if task.acceptance:
        print("\n验收：")
        for item in task.acceptance:
            mark = "通过" if item["passed"] else "未通过"
            print(f"  [{mark}] {item['name']:<22} {item['detail']}")

    if task.status == TaskStatus.SUCCEEDED:
        print("\n产物：")
        for name in ("report.md", "sources.json", "task.json", "trace.jsonl"):
            print(f"  {store.dir(task.id) / name}")


def _print_task(task: Task, store: TaskStore) -> None:
    print(f"任务：{task.id}")
    print(f"目标：{task.spec.goal}")
    print(f"状态：{task.status.value}")
    if task.error:
        print(f"原因：{task.error}")
    if task.plan:
        print("\n计划：")
        for index, step in enumerate(task.plan.steps, 1):
            tool = step.tool or "think"
            print(f"  {index}. [{step.status.value}] [{tool}] {step.goal}")
    if task.acceptance:
        print("\n验收：")
        for item in task.acceptance:
            mark = "通过" if item["passed"] else "未通过"
            print(f"  [{mark}] {item['name']:<22} {item['detail']}")
    if task.artifacts:
        print("\n产物：")
        for item in task.artifacts:
            print(f"  {store.root / item}")


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass

    parser = argparse.ArgumentParser(prog="zgent task", description="任务型 Harness：研究并产出带来源的报告")
    parser.add_argument("goal", nargs="*", help="任务目标")
    parser.add_argument("--provider", choices=["openai", "mock"], help="模型提供方")
    parser.add_argument("--offline", action="store_true", help="离线脚本化模式，不联网、不调用模型")
    parser.add_argument("--resume", nargs="?", const="last", help="恢复任务：传 ID，或省略表示最近一次")
    parser.add_argument("--list", action="store_true", help="列出任务")
    parser.add_argument("--show", help="查看指定任务详情")
    parser.add_argument("--min-sources", type=int, default=3, help="至少引用的来源数")
    parser.add_argument("--max-steps", type=int, default=8, help="最大执行步数")
    parser.add_argument("--max-seconds", type=float, default=900.0, help="最大执行时长")
    parser.add_argument("--max-repairs", type=int, default=1, help="验收失败后的最大修复次数")
    args = parser.parse_args(argv)

    config = Config.from_env(Path.cwd(), default_app_dir())
    if args.provider:
        config.provider = args.provider
    store = TaskStore(config.state_dir)

    if args.list:
        rows = store.summaries()
        if not rows:
            print("还没有任务。")
            return 0
        print(f"{'ID':<24} {'状态':<12} 目标")
        for row in rows:
            print(f"{row['id']:<24} {row['status']:<12} {row['goal'][:50]}")
        return 0

    if args.show:
        try:
            _print_task(store.load(args.show), store)
        except FileNotFoundError as exc:
            print(exc)
            return 2
        return 0

    resume = args.resume is not None
    if resume:
        if args.resume in (None, "last"):
            task = store.latest()
            if task is None:
                print("没有可恢复的任务。")
                return 2
        else:
            try:
                task = store.load(args.resume)
            except FileNotFoundError as exc:
                print(exc)
                return 2
        if task.status == TaskStatus.SUCCEEDED:
            print(f"任务 {task.id} 已完成，无需恢复。")
            _print_result(task, store)
            return 0
    else:
        goal = " ".join(args.goal).strip()
        if not goal:
            print('请给出任务目标，例如：zgent task "研究一下任务型 Agent Harness 的关键设计"')
            return 2
        spec = ResearchTemplate().build_spec(
            goal,
            min_sources=args.min_sources,
            max_steps=args.max_steps,
            max_seconds=args.max_seconds,
            max_repairs=args.max_repairs,
        )
        task = store.create(spec)

    offline = args.offline or config.provider in {"mock", "offline"}
    if offline:
        provider = ScriptedProvider()
        registry = build_offline_registry()
        model_label = "scripted（离线）"
    else:
        provider = OpenAICompatProvider(config.base_url, config.api_key, config.model, config.temperature)
        registry = build_tools()
        register_search(registry)
        model_label = config.model

    engine = TaskEngine(
        provider=provider,
        gateway=ToolGateway(registry, approver=_approver),
        store=store,
        template=ResearchTemplate(),
        on_event=_on_event,
    )

    print(f"任务 {task.id}")
    print(f"目标 {task.spec.goal}")
    print(f"模型 {model_label}")

    try:
        task = asyncio.run(engine.run(task, resume=resume))
    except KeyboardInterrupt:
        print(f"\n已中断。恢复：zgent task --resume {task.id}")
        return 130

    _print_result(task, store)
    return 0 if task.status == TaskStatus.SUCCEEDED else 1


if __name__ == "__main__":
    raise SystemExit(main())
