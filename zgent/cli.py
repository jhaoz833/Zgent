from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from .config import Config
from .events import Event
from .loop import Agent, build_system_prompt
from .memory.session import Session
from .profile import ProfileStore
from .providers.base import Provider
from .providers.mock import MockProvider
from .providers.openai_compat import OpenAICompatProvider
from .skills import Skill, load_skills
from .tools.builtin import build_tools

HELP = """命令
  /skill <名字>   切换体验包（如 /skill tutor）
  /skills         列出可用体验包
  /new            开一个新会话
  /help           显示这份帮助
  /exit           退出
"""


def _make_provider(config: Config) -> Provider:
    if config.provider in {"mock", "offline"}:
        return MockProvider()
    return OpenAICompatProvider(config.base_url, config.api_key, config.model, config.temperature)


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
        f"\nZgent 0.1  ·  模型 {model}  ·  体验包 {skill.name if skill else '无'}\n"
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
                print("  还没有体验包。在 skills/<名字>/SKILL.md 里新增。")
            for item in skills.values():
                print(f"  {item.name:<10} {item.description}")
            continue
        if line.startswith("/skill"):
            name = line.partition(" ")[2].strip()
            if name not in skills:
                print(f"  没有体验包 {name or '(空)'}。可用：{', '.join(skills) or '无'}")
                continue
            skill = skills[name]
            agent.skill_name = skill.name
            agent.system_prompt = build_system_prompt(skill, str(config.workspace))
            if profile is not None:
                profile.emit(
                    "evidence",
                    "skill_switched",
                    session=agent.session.id,
                    payload={"skill": skill.name},
                )
            print(f"  · 已切换到体验包 {skill.name}")
            continue
        if line == "/new":
            agent.session = Session.new(config.sessions_dir)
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
    parser = argparse.ArgumentParser(prog="zgent", description="面向 Z 世代的探索 / 学习 / 娱乐 Agent Harness")
    parser.add_argument("-p", "--prompt", help="单次执行后退出，不进入交互模式")
    parser.add_argument("-s", "--skill", help="启动时启用的体验包")
    parser.add_argument("--list-skills", action="store_true", help="列出体验包后退出")
    parser.add_argument("--resume", action="store_true", help="继续最近一次会话")
    parser.add_argument("--provider", choices=["openai", "mock"], help="模型提供方")
    parser.add_argument("-m", "--model", help="覆盖 ZGENT_MODEL")
    parser.add_argument("--base-url", help="覆盖 ZGENT_BASE_URL")
    parser.add_argument("--max-steps", type=int, help="单轮最大步数")
    parser.add_argument("--no-profile", action="store_true", help="本次不写入用户模型")
    args = parser.parse_args(argv)

    config = Config.from_env(Path(__file__).resolve().parent.parent)
    if args.provider:
        config.provider = args.provider
    if args.model:
        config.model = args.model
    if args.base_url:
        config.base_url = args.base_url
    if args.max_steps:
        config.max_steps = args.max_steps

    skills = load_skills(config.skills_dir)

    if args.list_skills:
        if not skills:
            print("还没有体验包。在 skills/<名字>/SKILL.md 里新增。")
        for item in skills.values():
            print(f"{item.name:<10} {item.description}")
        return 0

    skill = None
    if args.skill:
        skill = skills.get(args.skill)
        if skill is None:
            print(f"没有体验包 {args.skill}。可用：{', '.join(skills) or '无'}")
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

    agent = Agent(
        provider=_make_provider(config),
        tools=build_tools(),
        session=session,
        system_prompt=build_system_prompt(skill, str(config.workspace)),
        max_steps=config.max_steps,
        skill_name=skill.name if skill else None,
    )

    if args.prompt:
        return await _run_once(agent, args.prompt)
    return await _repl(agent, config, skills, skill, profile)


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
