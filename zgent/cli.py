from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from . import __version__
from .config import Config, default_app_dir
from .context import ContextBudget
from .contracts import VerificationSpec
from .events import Event
from .loop import Agent, build_system_prompt
from .memory.evidence import EvidenceStore
from .memory.session import Session
from .modes import (
    EFFORT_LEVELS,
    PERMISSION_MODES,
    RUN_MODES,
    effort_budget,
    normalize_effort,
    normalize_permission,
    normalize_run_mode,
)
from .profile import ProfileStore
from .providers.base import Provider
from .providers.mock import MockProvider
from .providers.openai_compat import OpenAICompatProvider
from .skills import Skill, load_skills
from .tools.builtin import build_tools
from .tools.gateway import ToolGateway
from .tools.todo import TodoList

HELP = """命令
  /skill <名字>   切换能力包（如 /skill research）
  /skills         列出可用能力包
  /plan           查看当前任务清单
  /effort <档位>  推理档位：low/medium/high/xhigh/max
  /permission <模式>  权限模式：ask/smart/auto/readonly
  /mode <模式>    计划或执行：plan/act
  /new            开一个新会话
  /help           显示这份帮助
  /exit           退出
"""


def _make_provider(config: Config) -> Provider:
    if config.provider in {"mock", "offline"}:
        return MockProvider()
    return OpenAICompatProvider(
        config.base_url,
        config.api_key,
        config.model,
        config.temperature,
        timeout=config.timeout,
        max_tokens=config.max_tokens,
        include_usage=config.include_usage,
        send_reasoning_effort=config.send_reasoning_effort,
    )


def _terminal_approver(name: str, args: dict) -> bool:
    """终端里的审批：把即将执行的命令打印出来，等用户敲 y/n。"""
    print(f"\n  ? 需要批准 {name}：{json.dumps(args, ensure_ascii=False)}")
    try:
        answer = input("  批准执行？[y/N] ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        return False
    return answer in {"y", "yes"}


class Renderer:
    """把事件流渲染到终端。Web 端会换成另一套渲染器，事件本身不变。"""

    def __init__(self) -> None:
        self._streaming = False

    def handle(self, event: Event) -> None:
        kind = event.type
        if kind == "text_delta":
            print(event.data["text"], end="", flush=True)
            self._streaming = True
        elif kind == "tool_call":
            self._break()
            print(f"  · 调用 {event.data['name']} {event.data['arguments']}")
        elif kind == "tool_result":
            output = " ".join(event.data["output"].split())
            if len(output) > 120:
                output = output[:120] + "…"
            print(f"  · 返回 {output}")
        elif kind == "approval_required":
            self._break()
            print(f"  · 等待批准 {event.data['name']}")
        elif kind == "approval_resolved":
            self._break()
            print(f"  · {'已批准' if event.data.get('approved') else '已拒绝'} {event.data['name']}")
        elif kind == "todo_updated":
            self._break()
            print(f"  · 任务清单 {event.data.get('completed', 0)}/{event.data.get('total', 0)}")
            for item in event.data.get("items", []):
                mark = {"pending": " ", "in_progress": "~", "completed": "x"}.get(item["status"], " ")
                print(f"    [{mark}] {item['content']}")
        elif kind == "workspace_changed":
            self._break()
            print(f"  · 工作区已更新（{event.data['tool']}）")
        elif kind == "skill_selected":
            self._break()
            print(f"  · 自动选择能力包：{event.data['name']}（{event.data['score']:.2f}）")
        elif kind == "verification":
            self._break()
            mark = "通过" if event.data["passed"] else "未通过"
            print(f"  · 验收{mark}")
            for check in event.data.get("checks", []):
                if not check.get("passed"):
                    print(f"    - {check.get('name')}: {check.get('detail', '')}")
        elif kind == "repair_started":
            self._break()
            print(f"  · 开始修复 {event.data['attempt']}/{event.data['max_repairs']}")
        elif kind == "context_compacted":
            self._break()
            dropped = event.data.get("dropped_messages", 0)
            kept = event.data.get("kept_tokens", 0)
            print(f"  · 上下文已压缩（丢弃 {dropped} 条历史，保留约 {kept} token）")
        elif kind == "usage":
            self._break()
            total = event.data.get("total_tokens", 0)
            mark = "（估算）" if event.data.get("estimated") else ""
            print(f"  · 用量 {total} token{mark}")
        elif kind == "notice":
            self._break()
            print(f"  · {event.data['message']}")
        elif kind == "error":
            self._break()
            print(f"  ! {event.data['message']}")

    def _break(self) -> None:
        if self._streaming:
            print()
            self._streaming = False


def _banner(config: Config, agent: Agent, skill: Skill | None) -> str:
    model = "mock（离线）" if config.provider in {"mock", "offline"} else config.model
    return (
        f"\nZgent {__version__}  ·  模型 {model}  ·  能力包 {skill.name if skill else '无'}\n"
        f"会话 {agent.session.path}\n"
        "输入 /help 看命令，/exit 退出。"
    )


async def _run_once(agent: Agent, prompt: str) -> int:
    renderer = Renderer()
    async for event in agent.run(prompt):
        renderer.handle(event)
    return 0


async def _repl(
    agent: Agent,
    config: Config,
    skills: dict[str, Skill],
    skill: Skill | None,
    profile: ProfileStore | None = None,
    agent_root: Path | None = None,
) -> int:
    print(_banner(config, agent, skill))
    renderer = Renderer()

    while True:
        try:
            line = (await asyncio.to_thread(input, "\n你 > ")).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break

        if not line:
            continue
        if line in {"/exit", "/quit"}:
            break
        if line == "/help":
            print(HELP)
            continue
        if line == "/skills":
            if not skills:
                print("  还没有能力包。在 skills/<名字>/SKILL.md 里新增。")
            for item in skills.values():
                print(f"  {item.name:<10} {item.description}")
            continue
        if line.startswith("/skill"):
            name = line.partition(" ")[2].strip()
            if name not in skills:
                print(f"  没有能力包 {name or '(空)'}。可用：{', '.join(skills) or '无'}")
                continue
            skill = skills[name]
            agent.skill_name = skill.name
            agent.system_prompt = build_system_prompt(skill, str(agent_root))
            if profile is not None:
                profile.emit(
                    "evidence",
                    "skill_switched",
                    session=agent.session.id,
                    payload={"skill": skill.name},
                )
            print(f"  · 已切换到能力包 {skill.name}")
            continue
        if line == "/plan":
            print(agent.todos.render() if agent.todos else "  （暂无任务清单）")
            continue
        if line.startswith("/effort"):
            value = line.partition(" ")[2].strip()
            if value and value not in EFFORT_LEVELS:
                print(f"  档位只能是：{', '.join(EFFORT_LEVELS)}")
                continue
            agent.effort = normalize_effort(value)
            print(f"  · 推理档位：{agent.effort}（执行预算 ×{effort_budget(agent.effort)}）")
            continue
        if line.startswith("/permission"):
            value = line.partition(" ")[2].strip()
            if value and value not in PERMISSION_MODES:
                print(f"  权限模式只能是：{', '.join(PERMISSION_MODES)}")
                continue
            agent.permission = normalize_permission(value)
            if agent.gateway is not None:
                agent.gateway.approval_mode = agent.permission
            print(f"  · 权限模式：{agent.permission}")
            continue
        if line.startswith("/mode"):
            value = line.partition(" ")[2].strip()
            if value and value not in RUN_MODES:
                print(f"  模式只能是：{', '.join(RUN_MODES)}")
                continue
            agent.run_mode = normalize_run_mode(value)
            print(f"  · 模式：{agent.run_mode}")
            continue
        if line == "/new":
            agent.session = Session.new(config.sessions_dir)
            agent.todos = TodoList()
            print(f"  · 新会话 {agent.session.id}")
            continue

        try:
            async for event in agent.run(line):
                renderer.handle(event)
        except KeyboardInterrupt:
            renderer._break()
            print("  · 已中断")
        renderer._break()

    return 0


async def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="zgent", description="面向通用任务的 Agent Harness")
    parser.add_argument("-p", "--prompt", help="单次执行后退出，不进入交互模式")
    parser.add_argument("-s", "--skill", help="启动时启用的能力包")
    parser.add_argument("--list-skills", action="store_true", help="列出能力包后退出")
    parser.add_argument("--resume", action="store_true", help="继续最近一次会话")
    parser.add_argument("--provider", choices=["openai", "mock"], help="模型提供方")
    parser.add_argument("-m", "--model", help="覆盖 ZGENT_MODEL")
    parser.add_argument("--base-url", help="覆盖 ZGENT_BASE_URL")
    parser.add_argument("--max-steps", type=int, help="单轮最大步数")
    parser.add_argument("--max-repairs", type=int, default=1, help="验收失败后的最大修复次数")
    parser.add_argument("--context-tokens", type=int, help="单次请求的上下文预算（token），超出自动压缩")
    parser.add_argument("--include-usage", action="store_true", help="向模型服务显式请求 token 用量")
    parser.add_argument("--accept", action="append", default=[], help="自然语言验收标准，可重复")
    parser.add_argument("--require-section", action="append", default=[], help="输出必须包含的章节，可重复")
    parser.add_argument("--min-chars", type=int, default=0, help="输出最少字符数")
    parser.add_argument("--verify", action="store_true", help="启用独立模型验收器（需要 --accept）")
    parser.add_argument("--no-memory", action="store_true", help="本次不读写证据记忆")
    parser.add_argument("--no-auto-skill", action="store_true", help="关闭自动能力包选择")
    parser.add_argument("--no-profile", action="store_true", help="本次不写入用户模型")
    parser.add_argument("--no-tools", action="store_true", help="只保留计算/时间/联网，不开放工作区文件与命令")
    parser.add_argument("--work-in-project", action="store_true",
                        help="允许 Agent 直接在项目目录里建文件夹、写文件、跑命令（.zgent/ 写保护），而不是只写沙箱")
    parser.add_argument("--auto-approve", action="store_true", help="跳过命令执行的交互式批准（仅用于可信环境）")
    parser.add_argument("--effort", choices=list(EFFORT_LEVELS),
                        help="推理档位：缩放执行预算（low/medium/high/xhigh/max）")
    parser.add_argument("--permission", choices=list(PERMISSION_MODES),
                        help="权限模式：ask 每次询问 / smart 智能授权 / auto 全放行 / readonly 只读")
    parser.add_argument("--run-mode", choices=list(RUN_MODES),
                        help="plan 只读调研出方案，act 可以写文件跑命令")
    args = parser.parse_args(argv)

    config = Config.from_env(
        Path(__file__).resolve().parent.parent, default_app_dir()
    )
    if args.provider:
        config.provider = args.provider
    if args.model:
        config.model = args.model
    if args.base_url:
        config.base_url = args.base_url
    if args.max_steps:
        config.max_steps = args.max_steps
    if args.context_tokens:
        config.context_tokens = args.context_tokens
    if args.include_usage:
        config.include_usage = True
    if args.work_in_project:
        config.work_in_project = True

    skills = load_skills(config.skills_dir)

    if args.list_skills:
        if not skills:
            print("还没有能力包。在 skills/<名字>/SKILL.md 里新增。")
        for item in skills.values():
            print(f"{item.name:<10} {item.description}")
        return 0

    skill = None
    if args.skill:
        skill = skills.get(args.skill)
        if skill is None:
            print(f"没有能力包 {args.skill}。可用：{', '.join(skills) or '无'}")
            return 2

    session = Session.latest(config.sessions_dir) if args.resume else None
    if session is None:
        session = Session.new(config.sessions_dir)

    profile = None if args.no_profile else ProfileStore(config.state_dir)
    if profile is not None:
        profile.emit(
            "evidence",
            "session_started",
            session=session.id,
            payload={"skill": skill.name if skill else "", "resume": bool(args.resume)},
        )

    if args.verify and not args.accept:
        print("--verify 需要至少一个 --accept 验收标准。")
        return 2

    # 默认只在一个隔离工作区里读写与执行命令，源仓库不会被改动；
    # --work-in-project（或项目设置里开了开关）时直接以项目根为工作区。
    agent_root = config.state_dir / "workspace"
    todos = TodoList()
    registry = build_tools(
        None if args.no_tools else agent_root,
        todos,
        project_dir=config.workspace,
        work_in_project=config.work_in_project,
    )
    verification = None
    if args.require_section or args.min_chars:
        verification = VerificationSpec(
            min_chars=args.min_chars,
            required_sections=args.require_section,
            forbidden_markers=["TODO", "待补充", "（略）", "(略)"],
        )
    memory = None if args.no_memory else EvidenceStore(config.state_dir / "memory")
    # 三个标准件：档位、权限、计划/执行。命令行与界面共用同一套语义。
    effort = normalize_effort(args.effort)
    permission = normalize_permission(args.permission)
    if args.auto_approve:
        permission = "auto"
    run_mode = normalize_run_mode(args.run_mode)
    provider = _make_provider(config)
    with_effort = getattr(provider, "with_effort", None)
    if callable(with_effort):
        provider = with_effort(effort)
    agent = Agent(
        provider=provider,
        tools=registry,
        session=session,
        system_prompt=build_system_prompt(skill, str(agent_root)),
        max_steps=config.max_steps,
        skill_name=skill.name if skill else None,
        gateway=ToolGateway(
            registry,
            approver=(lambda name, args: True) if permission == "auto" else _terminal_approver,
            approval_mode=permission,
        ),
        memory=memory,
        skills=skills,
        auto_skill=skill is None and not args.no_auto_skill,
        model_verification=args.verify,
        max_repairs=args.max_repairs,
        acceptance=args.accept,
        verification=verification,
        todos=todos,
        context_budget=ContextBudget(max_tokens=config.context_tokens),
        effort=effort,
        permission=permission,
        run_mode=run_mode,
    )

    if args.prompt:
        return await _run_once(agent, args.prompt)
    return await _repl(agent, config, skills, skill, profile, agent_root)


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass
    if len(sys.argv) > 1 and sys.argv[1] == "task":
        from .tasks.cli import main as task_main

        raise SystemExit(task_main(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] == "code":
        from .tasks.code_cli import main as code_main

        raise SystemExit(code_main(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] == "profile":
        from .profile.cli import main as profile_main

        raise SystemExit(profile_main(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] == "eval":
        from .eval.cli import main as eval_main

        raise SystemExit(eval_main(sys.argv[2:]))
    raise SystemExit(asyncio.run(_main()))


if __name__ == "__main__":
    main()
