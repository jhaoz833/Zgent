from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from ..config import Config, default_app_dir
from ..providers.openai_compat import OpenAICompatProvider
from ..tasks.code_scripted import CodeScriptedProvider, make_demo_repo
from ..tasks.sandbox import SandboxUnavailable, resolve_sandbox
from .dual import FIXTURES, audit_visible_repo, build_agent_repo, build_hidden_tests
from .fixture import build_fixture
from .provider import NoThinkProvider
from .runner import (
    EvalOptions,
    render_dual_table,
    render_table,
    run_suite,
    summarize,
    write_report,
)
from .tasks import select_tasks


def _prepare_repos(state_dir: Path, with_dual: bool = False) -> tuple[dict[str, Path], dict[str, Path]]:
    root = state_dir / "eval" / "repos"
    pylib = build_fixture(root / "pylib")
    demo = root / "demo"
    make_demo_repo(demo)
    repos: dict[str, Path] = {"pylib": pylib, "demo": demo}
    hidden_roots: dict[str, Path] = {}
    if with_dual:
        for fixture in FIXTURES:
            repos[f"dual/{fixture.id}"] = build_agent_repo(fixture, root / "dual" / fixture.id)
            hidden_roots[fixture.id] = build_hidden_tests(
                fixture, state_dir / "eval" / "hidden" / fixture.id
            )
    return repos, hidden_roots


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass

    parser = argparse.ArgumentParser(
        prog="zgent eval",
        description="评测底座：把当前代码闭环当一条策略，跑固定任务集并产出指标表",
    )
    parser.add_argument(
        "--strategy",
        choices=["direct", "ask", "never", "no-ask", "always-ask", "adaptive"],
        default="direct",
        help=(
            "direct：用户直接给出验证命令；"
            "ask：每次必问验证方式；"
            "never：不问也不提供验证命令；"
            "no-ask / always-ask / adaptive：v3 澄清对照，"
            "adaptive 由 decide_clarification 决定是否追问"
        ),
    )
    parser.add_argument(
        "--suite",
        choices=["base", "v2-pilot", "v3-pilot"],
        default="base",
        help=(
            "任务集：base 为原有 21 条；v2-pilot 为 6 条任务 × 3 种歧义变体；"
            "v3-pilot 为双意图夹具 + 可解析对照"
        ),
    )
    parser.add_argument("--offline", action="store_true", help="离线脚本化 Provider（只能跑 demo 任务）")
    parser.add_argument("--provider", choices=["openai", "mock"], help="模型提供方")
    parser.add_argument("--seeds", type=int, default=1, help="每个任务重复次数（真实模型建议 5）")
    parser.add_argument("--limit", type=int, default=0, help="只跑前 N 条任务")
    parser.add_argument("--only", default="", help="按任务 ID / 仓库名 / 分类筛选，逗号分隔")
    parser.add_argument("--run-id", default="", help="指定运行 ID（默认为时间戳）")
    parser.add_argument("--max-reads", type=int, default=6, help="单任务只读工具调用上限")
    parser.add_argument("--context-chars", type=int, default=8000, help="上下文预算（字符）")
    parser.add_argument("--call-timeout", type=float, default=180.0, help="单次模型调用超时（秒）")
    parser.add_argument("--max-tokens", type=int, default=1024, help="单次模型输出 token 上限")
    parser.add_argument("--test-timeout", type=float, default=120.0, help="单次验证命令超时（秒）")
    parser.add_argument("--max-attempts", type=int, default=3, help="执行阶段最多尝试次数")
    parser.add_argument(
        "--sandbox",
        choices=["auto", "local", "wsl", "docker"],
        default="auto",
        help="执行后端；auto 优先 Docker，缺失时回退本地子进程",
    )
    parser.add_argument(
        "--flat-plan",
        action="store_true",
        help="让模型直接输出计划 JSON（不调用 submit_plan）；默认走产品默认的 submit_plan",
    )
    parser.add_argument(
        "--no-think",
        action="store_true",
        help="评测时在 system 末尾追加 /no_think，关闭 Qwen3 思考模式",
    )
    parser.add_argument("--json", action="store_true", help="额外打印 JSON 汇总")
    args = parser.parse_args(argv)

    config = Config.from_env(Path.cwd(), default_app_dir())
    if args.provider:
        config.provider = args.provider

    tasks = select_tasks(args.only, args.limit, args.suite)
    if not tasks:
        print("没有匹配到任务，检查 --only / --limit / --suite。")
        return 2

    offline = args.offline or config.provider in {"mock", "offline"}
    if offline:
        unsupported = [task.id for task in tasks if task.repo != "demo"]
        if unsupported:
            print(
                "离线 scripted Provider 只覆盖 demo 仓库，无法跑 "
                f"{len(unsupported)} 条真实任务。冒烟请用 --only demo-add，"
                "全量评测请去掉 --offline 并接入真实模型。"
            )
            return 2

    try:
        sandbox = resolve_sandbox(args.sandbox)
    except SandboxUnavailable as exc:
        print(f"执行后端不可用：{exc}")
        return 2

    repos, hidden_roots = _prepare_repos(config.state_dir, with_dual=args.suite == "v3-pilot")
    if args.suite == "v3-pilot":
        failed = False
        for fixture in FIXTURES:
            report = audit_visible_repo(fixture, repos[f"dual/{fixture.id}"])
            status = "通过" if report["ok"] else "未通过"
            print(f"泄漏审计 {fixture.id}：{status}")
            for problem in report["problems"]:
                print(f"  - {problem}")
                failed = True
        if failed:
            print("可见仓库存在泄漏，v3 评测不具备构念效度，已中止。")
            return 2
    run_id = args.run_id.strip() or time.strftime("%Y%m%d-%H%M%S")
    run_dir = config.state_dir / "eval" / "runs" / run_id

    if offline:
        provider = CodeScriptedProvider()
        provider_label = "scripted（离线）"
        seeds = 1
    else:
        provider = OpenAICompatProvider(
            config.base_url,
            config.api_key,
            config.model,
            config.temperature,
            max_tokens=args.max_tokens,
        )
        if args.no_think:
            provider = NoThinkProvider(provider)
        provider_label = config.model + (" + no_think" if args.no_think else "")
        seeds = max(1, args.seeds)

    opts = EvalOptions(
        run_dir=run_dir,
        strategy=args.strategy,
        seeds=seeds,
        max_reads=args.max_reads,
        context_chars=args.context_chars,
        call_timeout=args.call_timeout,
        max_tokens=args.max_tokens,
        test_timeout=args.test_timeout,
        max_attempts=args.max_attempts,
        flat_plan=args.flat_plan,
        sandbox=sandbox,
        hidden_roots=hidden_roots,
        on_progress=print,
    )

    print(f"运行 {run_id}")
    print(f"策略 {args.strategy} · 任务集 {args.suite} · 模型 {provider_label} · 任务 {len(tasks)} × {seeds} seed")
    print(f"执行 {sandbox.describe()}")
    if sandbox.name == "local":
        print("注意：未启用 Docker 隔离，验证命令在本地子进程运行（工作目录限定在快照内）")
    print()

    try:
        results = run_suite(tasks, repos, provider, opts)
    except KeyboardInterrupt:
        print("\n已中断。已完成的结果保留在 results.jsonl。")
        return 130

    if not results:
        print("没有产生任何结果。")
        return 1

    print()
    print(render_table(results))
    stats = summarize(results)
    print(
        f"\n汇总：成功率 {stats['success_rate']:.1%}（{stats.get('success', 0)}/{stats['total']} 次）"
        f" · 平均尝试 {stats['mean_attempts']}"
        f" · 平均澄清 {stats['mean_clarify']}"
        f" · 提问率 {stats['ask_rate']:.1%}"
        f" · 平均改动 {stats['mean_changed_lines']} 行"
        f" · 平均耗时 {stats['mean_duration']}s"
        f" · 命中 {stats['hit_rate']:.1%}"
        f" · 意图熵 {stats['mean_intent_entropy']}"
        f" · 意图不确定度 {stats['mean_intent_uncertainty']}"
        f" · 隐藏意图正确率 {stats['intent_accuracy']:.1%}"
    )
    if stats["dual_runs"] or any(item.condition for item in results):
        print()
        print(render_dual_table(results))
    report = write_report(results, opts, provider_label, run_id)
    print(f"报告：{report}")
    print(f"明细：{run_dir / 'results.jsonl'}")
    if args.json:
        print(json.dumps({"summary": stats}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
