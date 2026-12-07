from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from ..config import Config, default_app_dir
from ..intent import analyze_intent, decide_clarification
from ..profile import (
    ProfileStore,
    project_scope,
    record_answer,
    record_clarification,
    record_spec_confirmed,
)
from ..providers.openai_compat import OpenAICompatProvider
from ..workspace import Workspace, create_snapshot
from ..tools.base import ToolRegistry
from .code import CodeTemplate
from .code_engine import CodeTaskEngine
from .code_scripted import CodeScriptedProvider, make_demo_repo
from .gateway import ToolGateway
from .models import Task, TaskStatus
from .sandbox import SandboxUnavailable, resolve_sandbox
from .store import TaskStore


def build_readonly_registry(workspace: Workspace) -> ToolRegistry:
    registry = ToolRegistry()

    @registry.tool("列出仓库中的目录内容")
    def list_dir(path: str = ".", limit: int = 200) -> str:
        return workspace.list_dir(path, limit)

    @registry.tool("读取仓库文件，返回带行号的文本")
    def read_file(path: str, start: int = 1, limit: int = 200) -> str:
        return workspace.read_file(path, start, limit)

    @registry.tool("在仓库中按正则搜索代码，返回 文件:行号: 内容")
    def search_code(query: str, glob: str = "*.py", limit: int = 40) -> str:
        return workspace.search_code(query, glob, limit)

    return registry


def _on_event(event: dict) -> None:
    kind = event["type"]
    data = event.get("data", {})

    if kind == "investigation_step":
        mark = "ok" if data.get("ok") else "失败"
        args = json.dumps(data.get("args", {}), ensure_ascii=False)
        print(f"  · [{data.get('id')}] {data.get('tool')} {args}  {mark} {data.get('duration')}s")
    elif kind == "proposal_submitted":
        print(f"  · 计划已提交：{data.get('changes')} 项修改，{data.get('findings')} 条定位")
    elif kind == "readonly_check":
        mark = "通过" if data.get("ok") else "未通过"
        print(f"  · 只读校验：{mark}（指纹 {data.get('fingerprint')}）")
    elif kind == "patch_applied":
        files = ", ".join(data.get("files") or [])
        print(f"  · 补丁已应用（第 {data.get('attempt')} 次）：{files}，{data.get('diff_lines')} 行 diff")
    elif kind == "patch_rejected":
        print(f"  · 补丁被拒（第 {data.get('attempt')} 次）：{data.get('error')}")
    elif kind == "test_run":
        mark = "通过" if data.get("ok") else "失败"
        print(
            f"  · 验证{mark}（第 {data.get('attempt')} 次，退出码 {data.get('code')}，"
            f"{data.get('backend')}，{data.get('duration')}s）"
        )


def _print_result(task: Task, store: TaskStore) -> None:
    print("\n" + "=" * 58)
    print(f"状态：{task.status.value}")
    if task.error:
        print(f"原因：{task.error}")

    if task.acceptance:
        print("\n验收：")
        for item in task.acceptance:
            mark = "通过" if item["passed"] else "未通过"
            print(f"  [{mark}] {item['name']:<26} {item['detail']}")

    changes = (task.proposal or {}).get("changes") or []
    if changes:
        print("\n修改方案：")
        for index, change in enumerate(changes, 1):
            print(f"  {index}. {change.get('file')} — {change.get('description')}")

    execution = task.execution or {}
    if task.spec.write_files and execution:
        print("\n执行：")
        print(f"  后端：{execution.get('sandbox')}")
        print(f"  尝试：{execution.get('attempts', 0)} 次")
        print(f"  验证：{'通过' if execution.get('test_ok') else '未通过'}（{execution.get('test_detail')}）")
        if execution.get("changed_files"):
            print(f"  改动：{', '.join(execution['changed_files'])}")
        if execution.get("diff_artifact"):
            print(f"  diff：{store.root / execution['diff_artifact']}")

    print(f"\n调查：{len(task.investigation)} 次工具调用")
    print(f"快照：{task.repo.get('snapshot')}")
    if task.status == TaskStatus.SUCCEEDED:
        print(f"计划：{store.dir(task.id) / 'plan.md'}")


def _print_show(task: Task, store: TaskStore) -> None:
    print(f"任务：{task.id}")
    print(f"目标：{task.spec.goal}")
    print(f"状态：{task.status.value}")
    if task.error:
        print(f"原因：{task.error}")
    print(f"仓库：{task.repo.get('source')}")
    print(f"快照：{task.repo.get('snapshot')}")
    print(f"基线：{task.repo.get('baseline')}")

    proposal = task.proposal or {}
    if proposal:
        print("\n仓库理解：")
        print(f"  {proposal.get('summary', '')}")
        print("\n定位：")
        for finding in proposal.get("findings") or []:
            print(f"  - {finding.get('file')} — {finding.get('issue')}")
        print("\n修改方案：")
        for index, change in enumerate(proposal.get("changes") or [], 1):
            print(f"  {index}. {change.get('file')} — {change.get('description')}")

    if task.investigation:
        print("\n调查记录：")
        for record in task.investigation:
            mark = "ok" if record.get("ok") else "失败"
            print(f"  - {record.get('id')} {record.get('tool')} {json.dumps(record.get('args', {}), ensure_ascii=False)} ({mark})")

    if task.acceptance:
        print("\n验收：")
        for item in task.acceptance:
            mark = "通过" if item["passed"] else "未通过"
            print(f"  [{mark}] {item['name']:<26} {item['detail']}")

    if task.execution:
        print("\n执行记录：")
        for line in (task.execution.get("test_output") or "").strip().splitlines()[-10:]:
            print(f"  {line}")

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

    parser = argparse.ArgumentParser(
        prog="zgent code",
        description="代码闭环：只读调查 → 修改计划 → 应用补丁 → 沙箱验证",
    )
    parser.add_argument("goal", nargs="*", help="任务描述")
    parser.add_argument("--repo", help="Python 仓库路径（离线模式省略则使用内置演示仓库）")
    parser.add_argument("--test", default="", help="验证命令，例如 \"python -m pytest -q\"")
    parser.add_argument(
        "--execute",
        action="store_true",
        help="启用执行阶段：应用补丁并在沙箱里跑验证命令（必须配合 --test）",
    )
    parser.add_argument(
        "--sandbox",
        choices=["auto", "local", "wsl", "docker"],
        default="auto",
        help="执行后端：auto 优先 Docker，缺失时回退本地子进程",
    )
    parser.add_argument("--sandbox-distro", default="Ubuntu-22.04", help="wsl 后端使用的发行版")
    parser.add_argument("--sandbox-image", default="", help="docker 后端使用的镜像")
    parser.add_argument(
        "--test-timeout", type=float, default=180.0, help="单次验证命令的墙钟超时（秒）"
    )
    parser.add_argument(
        "--max-attempts",
        type=int,
        default=3,
        help="执行阶段最多尝试次数（补丁被拒或测试失败都会重试）",
    )
    parser.add_argument("--session", default="", help="会话 ID，用于把多次任务串到同一用户轨迹")
    parser.add_argument(
        "--no-profile",
        action="store_true",
        help="本次不写入用户模型（信号与假设）",
    )
    parser.add_argument("--offline", action="store_true", help="离线脚本化模式")
    parser.add_argument("--provider", choices=["openai", "mock"], help="模型提供方")
    parser.add_argument("--resume", nargs="?", const="last", help="恢复任务：传 ID，或省略表示最近一次")
    parser.add_argument("--show", help="查看指定任务详情")
    parser.add_argument("--max-reads", type=int, default=10, help="最大只读工具调用次数")
    parser.add_argument("--max-seconds", type=float, default=300.0, help="最大执行时长")
    parser.add_argument("--min-files", type=int, default=2, help="至少真实读取的文件数")
    parser.add_argument(
        "--context-chars",
        type=int,
        default=12000,
        help="上下文预算（字符），本地小模型建议 8000",
    )
    parser.add_argument(
        "--flat-plan",
        action="store_true",
        help="让模型直接输出 JSON 计划，不调用 submit_plan（适合本地小模型）",
    )
    parser.add_argument(
        "--call-timeout",
        type=float,
        default=180.0,
        help="单次模型调用的墙钟超时（秒）",
    )
    parser.add_argument(
        "--max-tokens",
        type=int,
        default=2048,
        help="单次模型输出的 token 上限，防止小模型无限生成",
    )
    args = parser.parse_args(argv)

    config = Config.from_env(Path.cwd(), default_app_dir())
    if args.provider:
        config.provider = args.provider
    store = TaskStore(config.state_dir)
    profile = None if args.no_profile else ProfileStore(config.state_dir)

    if args.show:
        try:
            _print_show(store.load(args.show), store)
        except FileNotFoundError as exc:
            print(exc)
            return 2
        return 0

    offline = args.offline or config.provider in {"mock", "offline"}

    if args.resume is not None:
        if args.resume == "last":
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
        snapshot = task.repo.get("snapshot")
        if not snapshot or not Path(snapshot).is_dir():
            print("任务快照不存在，无法恢复。")
            return 2
        workspace = Workspace(Path(snapshot))
        resume = True
        if task.status == TaskStatus.SUCCEEDED:
            print(f"任务 {task.id} 已完成，无需恢复。")
            _print_result(task, store)
            return 0
    else:
        goal = " ".join(args.goal).strip()
        if not goal:
            print('请给出任务描述，例如：zgent code --repo . "修复登录接口的边界问题"')
            return 2
        if offline and not args.repo:
            repo_path = config.state_dir / "demo_repo"
            make_demo_repo(repo_path)
        else:
            repo_path = Path(args.repo or ".").expanduser()
        if not repo_path.is_dir():
            print(f"仓库不存在：{repo_path}")
            return 2

        session = args.session.strip()
        scope = project_scope(repo_path)
        test_command = args.test
        extra_constraints: list[str] = []
        beliefs = profile.beliefs() if profile is not None else []
        known_files = list(Workspace(repo_path).digests())
        state = analyze_intent(goal, test_command, beliefs, (), args.min_files, known_files)
        decision = (
            decide_clarification(state, allowed=("verification",))
            if args.execute
            else None
        )
        if decision is not None:
            if profile is not None:
                record_clarification(
                    profile,
                    decision.dimension,
                    decision.question,
                    decision.reason,
                    scope,
                    goal,
                    session,
                )
            if not sys.stdin.isatty():
                hint = (
                    '请用 --test 指定验证命令，例如：--test "python -m pytest -q"'
                    if decision.dimension == "verification"
                    else "请在命令行补充必要信息后重试"
                )
                print(f"{decision.reason}。{hint}")
                return 2
            print(f"\n需要确认：{decision.question}")
            try:
                answer = input("你 > ").strip()
            except EOFError:
                answer = ""
            if not answer:
                print("已取消：缺少必要信息，执行阶段无法闭环。")
                return 2
            if decision.dimension == "verification":
                test_command = answer
            else:
                extra_constraints.append(f"用户澄清（{decision.dimension}）：{answer}")
            if profile is not None:
                record_answer(
                    profile, decision.dimension, decision.question, answer, scope, session
                )
            print(f"  · 已记录：{decision.dimension} = {answer}")

        spec = CodeTemplate.build_spec(
            goal,
            test_command=test_command,
            max_reads=args.max_reads,
            max_seconds=args.max_seconds,
            min_files=args.min_files,
            write_files=args.execute,
            session_id=session,
            extra_constraints=extra_constraints,
        )
        task = store.create(spec)
        snapshot = create_snapshot(repo_path, store.dir(task.id) / "repo")
        task.repo = {
            "source": snapshot.source,
            "snapshot": str(snapshot.root),
            "baseline": snapshot.baseline,
            "files": snapshot.files,
            "bytes": snapshot.bytes,
        }
        store.save(task)
        workspace = Workspace(snapshot.root)
        resume = False
        if profile is not None:
            record_spec_confirmed(profile, scope, goal, test_command, args.execute, session)

    before = workspace.fingerprint()

    sandbox = None
    if task.spec.write_files:
        try:
            sandbox = resolve_sandbox(args.sandbox, args.sandbox_image, args.sandbox_distro)
        except SandboxUnavailable as exc:
            print(f"执行后端不可用：{exc}")
            return 2

    if offline:
        provider = CodeScriptedProvider()
        model_label = "scripted（离线）"
    else:
        provider = OpenAICompatProvider(
            config.base_url,
            config.api_key,
            config.model,
            config.temperature,
            max_tokens=args.max_tokens,
        )
        model_label = config.model

    template = CodeTemplate(workspace)
    engine = CodeTaskEngine(
        provider=provider,
        gateway=ToolGateway(build_readonly_registry(workspace)),
        store=store,
        workspace=workspace,
        template=template,
        on_event=_on_event,
        max_reads=args.max_reads,
        context_chars=args.context_chars,
        flat_plan=args.flat_plan,
        call_timeout=args.call_timeout,
        sandbox=sandbox,
        test_timeout=args.test_timeout,
        max_attempts=args.max_attempts,
        profile=profile,
    )
    engine.before_fingerprint = before

    print(f"任务 {task.id}")
    print(f"目标 {task.spec.goal}")
    print(f"仓库 {task.repo.get('source')}")
    print(f"快照 {task.repo.get('snapshot')}")
    print(f"模型 {model_label}")
    if task.spec.session_id:
        print(f"会话 {task.spec.session_id}")
    if sandbox is not None:
        print(f"执行 {sandbox.describe()}")
        if sandbox.name == "local":
            print("注意：未启用 Docker 隔离，验证命令在本地子进程运行（工作目录限定在快照内）")

    try:
        task = asyncio.run(engine.run(task, resume=resume))
    except KeyboardInterrupt:
        print(f"\n已中断。恢复：zgent code --resume {task.id}")
        return 130

    _print_result(task, store)
    return 0 if task.status == TaskStatus.SUCCEEDED else 1


if __name__ == "__main__":
    raise SystemExit(main())
