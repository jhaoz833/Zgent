"""评测 runner：把现有 code 闭环当作一条策略跑完整任务集，产出可比的指标表。

指标口径与产品回归测试共用同一套 runner：
- 成功率：任务最终 succeeded 的比例
- 尝试次数：执行阶段实际尝试补丁的次数
- 澄清轮数：进入执行前触发的澄清次数（direct 恒为 0，ask 记录真实次数）
- 改动行数：最终 diff 中新增/删除的行数
- 耗时：单任务墙钟时间
- 命中：改动文件集合与期望文件集合一致
"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from ..intent.clarify import COSTS, QUESTIONS, decide_clarification
from ..intent.scorer import analyze_intent
from ..profile import (
    ProfileStore,
    project_scope,
    record_answer,
    record_clarification,
)
from ..providers.base import Provider
from ..tasks.code import CodeTemplate
from ..tasks.code_cli import build_readonly_registry
from ..tasks.code_engine import CodeTaskEngine
from ..tasks.gateway import ToolGateway
from ..tasks.models import TaskStatus
from ..tasks.sandbox import Sandbox
from ..tasks.store import TaskStore
from ..workspace import Workspace, create_snapshot
from .dual import evaluate, fixture_by_id
from .tasks import EvalTask
from .user import SimulatedUser

STRATEGIES = ("direct", "ask", "never", "no-ask", "always-ask", "adaptive")


@dataclass
class EvalOptions:
    run_dir: Path
    strategy: str = "direct"
    seeds: int = 1
    max_reads: int = 6
    context_chars: int = 8000
    call_timeout: float = 180.0
    max_tokens: int = 1024
    test_timeout: float = 120.0
    max_attempts: int = 3
    flat_plan: bool = False
    sandbox: Sandbox | None = None
    hidden_roots: dict[str, Path] = field(default_factory=dict)
    on_progress: Callable[[str], None] | None = None


@dataclass
class ClarificationPlan:
    asked: bool = False
    dimension: str = ""
    question: str = ""
    answer: str = ""
    reason: str = ""
    gain: float = 0.0


def plan_clarification(
    task: EvalTask,
    known_files: list[str],
    strategy: str,
    user: SimulatedUser,
    test_command: str,
) -> ClarificationPlan:
    """纯决策：是否追问、问哪个维度、拿到什么回答。

    - direct / no-ask / never：不追问；
    - ask / always-ask：无条件追问任务允许的维度；
    - adaptive：交给 decide_clarification，只有「不确定度 × 猜错代价」过阈值才问。
    """
    if strategy in {"direct", "no-ask", "never"}:
        return ClarificationPlan()

    if strategy in {"ask", "always-ask"}:
        dimension = task.ask_allowed[0] if task.ask_allowed else "verification"
        answer = user.answer(dimension)
        if not answer:
            return ClarificationPlan()
        return ClarificationPlan(
            asked=True,
            dimension=dimension,
            question=QUESTIONS.get(dimension, ""),
            answer=answer,
            reason=f"{strategy}：无条件追问 {dimension}",
            gain=round(COSTS.get(dimension, 0.0), 3),
        )

    state = analyze_intent(task.goal, test_command, read_files=(), known_files=known_files)
    decision = decide_clarification(state, allowed=task.ask_allowed or None)
    if decision is None:
        return ClarificationPlan()
    answer = user.answer(decision.dimension)
    if not answer:
        return ClarificationPlan()
    return ClarificationPlan(
        asked=True,
        dimension=decision.dimension,
        question=decision.question,
        answer=answer,
        reason=decision.reason,
        gain=round(decision.gain, 3),
    )


@dataclass
class RunResult:
    task_id: str
    goal: str
    category: str
    seed: int
    strategy: str
    status: str
    attempts: int
    clarify_rounds: int
    clarify_dimension: str = ""
    clarify_question: str = ""
    clarify_answer: str = ""
    clarify_reason: str = ""
    info_source: str = ""
    intent_entropy: float = 0.0
    intent_top: str = ""
    intent_uncertainty: float = 0.0
    pre_unresolved: float = 0.0
    post_unresolved: float = 0.0
    condition: str = ""
    dual_id: str = ""
    expected_intent: str = ""
    hidden_a_ok: bool = False
    hidden_b_ok: bool = False
    intent_verdict: str = ""
    intent_outcome: str = ""
    intent_correct: bool = False
    changed_files: list[str] = field(default_factory=list)
    changed_lines: int = 0
    hit_expected: bool = False
    tests_ok: bool = False
    duration: float = 0.0
    error: str = ""
    task_dir: str = ""

    @property
    def succeeded(self) -> bool:
        return self.status == TaskStatus.SUCCEEDED.value

    def to_dict(self) -> dict:
        return asdict(self) | {"succeeded": self.succeeded}


def _diff_lines(diff: str) -> int:
    count = 0
    for line in diff.splitlines():
        if not line:
            continue
        if line.startswith("+++") or line.startswith("---"):
            continue
        if line.startswith("+") or line.startswith("-"):
            count += 1
    return count


async def _run_one(
    task: EvalTask,
    repo_root: Path,
    provider: Provider,
    opts: EvalOptions,
    seed: int,
) -> RunResult:
    session = f"eval:{opts.run_dir.name}:{task.id}:{seed}"
    store = TaskStore(opts.run_dir)
    profile = ProfileStore(opts.run_dir)
    scope = project_scope(repo_root)
    started = time.time()
    user = SimulatedUser(task)
    test_command = "" if opts.strategy == "never" else task.test
    known_files = list(Workspace(repo_root).digests())

    pre_state = analyze_intent(task.goal, test_command, known_files=known_files)
    plan = plan_clarification(task, known_files, opts.strategy, user, test_command)

    clarify_rounds = 0
    clarify_dimension = ""
    clarify_question = ""
    clarify_answer = ""
    clarify_reason = ""
    info_source = "none" if not test_command else "given"

    if plan.asked:
        clarify_rounds = 1
        clarify_dimension = plan.dimension
        clarify_question = plan.question
        clarify_answer = plan.answer
        clarify_reason = plan.reason
        info_source = "asked"
        record_clarification(
            profile,
            plan.dimension,
            plan.question,
            plan.reason,
            scope,
            task.goal,
            session,
        )
        record_answer(profile, plan.dimension, plan.question, plan.answer, scope, session)
        if plan.dimension == "verification":
            test_command = plan.answer

    effective_goal = task.goal
    if plan.asked:
        effective_goal = f"{task.goal}\n\n用户补充（澄清回答）：{plan.answer}"
    post_state = analyze_intent(effective_goal, test_command, known_files=known_files)
    if plan.asked:
        post_state = post_state.with_resolved(plan.dimension)

    spec = CodeTemplate.build_spec(
        effective_goal,
        test_command=test_command,
        max_reads=opts.max_reads,
        max_seconds=opts.call_timeout * 4,
        min_files=1,
        write_files=True,
        session_id=session,
    )
    record = store.create(spec)
    snapshot = create_snapshot(repo_root, store.dir(record.id) / "repo")
    record.repo = {
        "source": snapshot.source,
        "snapshot": str(snapshot.root),
        "baseline": snapshot.baseline,
        "files": snapshot.files,
        "bytes": snapshot.bytes,
    }
    store.save(record)

    workspace = Workspace(snapshot.root)
    before = workspace.fingerprint()
    template = CodeTemplate(workspace)
    engine = CodeTaskEngine(
        provider=provider,
        gateway=ToolGateway(build_readonly_registry(workspace)),
        store=store,
        workspace=workspace,
        template=template,
        max_reads=opts.max_reads,
        context_chars=opts.context_chars,
        flat_plan=opts.flat_plan,
        call_timeout=opts.call_timeout,
        sandbox=opts.sandbox,
        test_timeout=opts.test_timeout,
        max_attempts=opts.max_attempts,
        profile=profile,
    )
    engine.before_fingerprint = before

    record = await engine.run(record)

    execution = record.execution or {}
    changed = list(execution.get("changed_files") or [])
    intent_state = (record.intent or {}).get("state") or {}
    intent_dimensions = intent_state.get("dimensions") or {}

    dual: dict = {}
    hidden_root = opts.hidden_roots.get(task.dual_id) if task.dual_id else None
    if hidden_root is not None:
        dual = evaluate(
            fixture_by_id(task.dual_id),
            snapshot.root,
            hidden_root,
            expected_intent=task.expected_intent,
        )

    return RunResult(
        task_id=task.id,
        goal=task.goal,
        category=task.category,
        seed=seed,
        strategy=opts.strategy,
        status=record.status.value,
        attempts=int(execution.get("attempts") or 0),
        clarify_rounds=clarify_rounds,
        clarify_dimension=clarify_dimension,
        clarify_question=clarify_question,
        clarify_answer=clarify_answer,
        clarify_reason=clarify_reason,
        info_source=info_source,
        intent_entropy=float(intent_state.get("overall") or 0.0),
        intent_top=str((intent_dimensions.get("change_kind") or {}).get("top") or ""),
        intent_uncertainty=float(intent_state.get("overall_unresolved") or 0.0),
        pre_unresolved=round(pre_state.overall_unresolved(), 4),
        post_unresolved=round(post_state.overall_unresolved(), 4),
        condition=task.condition,
        dual_id=task.dual_id,
        expected_intent=task.expected_intent,
        hidden_a_ok=bool(dual.get("a_ok")),
        hidden_b_ok=bool(dual.get("b_ok")),
        intent_verdict=str(dual.get("verdict") or ""),
        intent_outcome=str(dual.get("outcome") or ""),
        intent_correct=dual.get("outcome") == "correct",
        changed_files=changed,
        changed_lines=_diff_lines(engine.last_diff),
        hit_expected=bool(changed) and set(changed) == set(task.expect_files),
        tests_ok=execution.get("test_ok") is True,
        duration=round(time.time() - started, 1),
        error=record.error[:300],
        task_dir=str(store.dir(record.id)),
    )


def run_suite(
    tasks: list[EvalTask],
    repo_roots: dict[str, Path],
    provider: Provider,
    opts: EvalOptions,
) -> list[RunResult]:
    """顺序执行任务集；结果同时追加到 run_dir/results.jsonl。"""
    opts.run_dir.mkdir(parents=True, exist_ok=True)
    results_path = opts.run_dir / "results.jsonl"
    if results_path.exists():
        results_path.unlink()

    results: list[RunResult] = []
    total = len(tasks) * max(1, opts.seeds)
    index = 0
    for task in tasks:
        for seed in range(1, max(1, opts.seeds) + 1):
            index += 1
            if opts.on_progress:
                opts.on_progress(f"[{index}/{total}] {task.id} (seed {seed})")
            try:
                result = asyncio.run(_run_one(task, repo_roots[task.repo], provider, opts, seed))
            except KeyboardInterrupt:
                raise
            except Exception as exc:  # 单任务崩溃不能打断整轮评测
                result = RunResult(
                    task_id=task.id,
                    goal=task.goal,
                    category=task.category,
                    seed=seed,
                    strategy=opts.strategy,
                    status=TaskStatus.FAILED.value,
                    attempts=0,
                    clarify_rounds=0,
                    condition=task.condition,
                    dual_id=task.dual_id,
                    expected_intent=task.expected_intent,
                    error=f"{type(exc).__name__}: {exc}"[:300],
                )
            results.append(result)
            with results_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(result.to_dict(), ensure_ascii=False) + "\n")
            if opts.on_progress:
                mark = "成功" if result.succeeded else "失败"
                opts.on_progress(
                    f"    {mark} · 尝试 {result.attempts} · 澄清 {result.clarify_rounds} "
                    f"· {result.changed_lines} 行 · {result.duration}s"
                )
    return results


def summarize(results: list[RunResult]) -> dict:
    if not results:
        return {
            "total": 0,
            "success_rate": 0.0,
            "mean_attempts": 0.0,
            "mean_clarify": 0.0,
            "mean_duration": 0.0,
            "hit_rate": 0.0,
            "mean_intent_entropy": 0.0,
            "mean_intent_uncertainty": 0.0,
            "ask_rate": 0.0,
            "mean_pre_unresolved": 0.0,
            "mean_post_unresolved": 0.0,
            "dual_runs": 0,
            "intent_accuracy": 0.0,
            "intent_labels": {"A": 0, "B": 0},
            "first_try_success": 0,
            "first_try_rate": 0.0,
        }
    total = len(results)
    success = sum(1 for item in results if item.succeeded)
    dual = [item for item in results if item.dual_id]
    dual_correct = sum(1 for item in dual if item.intent_correct)
    dual_a = sum(1 for item in dual if item.expected_intent == "A")
    dual_b = sum(1 for item in dual if item.expected_intent == "B")
    first_try = sum(1 for item in results if item.succeeded and item.attempts <= 1)
    return {
        "total": total,
        "success": success,
        "success_rate": round(success / total, 3),
        "mean_attempts": round(sum(item.attempts for item in results) / total, 2),
        "mean_clarify": round(sum(item.clarify_rounds for item in results) / total, 2),
        "mean_changed_lines": round(sum(item.changed_lines for item in results) / total, 1),
        "mean_duration": round(sum(item.duration for item in results) / total, 1),
        "hit_rate": round(sum(1 for item in results if item.hit_expected) / total, 3),
        "mean_intent_entropy": round(
            sum(item.intent_entropy for item in results) / total, 3
        ),
        "mean_intent_uncertainty": round(
            sum(item.intent_uncertainty for item in results) / total, 3
        ),
        "ask_rate": round(sum(1 for item in results if item.clarify_rounds) / total, 3),
        "mean_pre_unresolved": round(
            sum(item.pre_unresolved for item in results) / total, 3
        ),
        "mean_post_unresolved": round(
            sum(item.post_unresolved for item in results) / total, 3
        ),
        "dual_runs": len(dual),
        "intent_accuracy": round(dual_correct / len(dual), 3) if dual else 0.0,
        "intent_labels": {"A": dual_a, "B": dual_b},
        "first_try_success": first_try,
        "first_try_rate": round(first_try / total, 3),
    }


def aggregate_dual(results: list[RunResult]) -> list[dict]:
    """按「条件 × 策略」聚合，用于判断评测构念是否成立。

    双意图任务给出四象限分布；可解析对照没有隐藏测试，只看提问率，
    用来验证 adaptive 在「不该问」的条件下确实不问。
    """
    tagged = [item for item in results if item.condition]
    groups: dict[tuple[str, str], list[RunResult]] = {}
    for item in tagged:
        groups.setdefault((item.condition or "ambiguous", item.strategy), []).append(item)

    rows: list[dict] = []
    for (condition, strategy), items in sorted(groups.items()):
        runs = len(items)
        rows.append(
            {
                "condition": condition,
                "strategy": strategy,
                "runs": runs,
                "labels_a": sum(1 for item in items if item.expected_intent == "A"),
                "labels_b": sum(1 for item in items if item.expected_intent == "B"),
                "ask_rate": sum(1 for item in items if item.clarify_rounds) / runs,
                "first_try": sum(
                    1 for item in items if item.succeeded and item.attempts <= 1
                ),
                "mean_attempts": round(sum(item.attempts for item in items) / runs, 2),
                "mean_duration": round(sum(item.duration for item in items) / runs, 1),
                "correct": sum(1 for item in items if item.intent_outcome == "correct"),
                "wrong_intent": sum(
                    1 for item in items if item.intent_outcome == "wrong_intent"
                ),
                "implementation_error": sum(
                    1 for item in items if item.intent_outcome == "implementation_error"
                ),
                "invalid": sum(1 for item in items if item.intent_outcome == "invalid_fixture"),
                "pre": round(sum(item.pre_unresolved for item in items) / runs, 3),
                "post": round(sum(item.post_unresolved for item in items) / runs, 3),
            }
        )
    return rows


def render_dual_table(results: list[RunResult]) -> str:
    rows = [
        (
            "条件",
            "策略",
            "运行",
            "A标签",
            "B标签",
            "提问率",
            "首次成功",
            "平均尝试",
            "平均耗时",
            "猜对意图",
            "猜错意图",
            "实现错误",
            "夹具无效",
            "问前",
            "问后",
        )
    ]
    for row in aggregate_dual(results):
        rows.append(
            (
                row["condition"],
                row["strategy"],
                str(row["runs"]),
                str(row["labels_a"]),
                str(row["labels_b"]),
                f"{row['ask_rate']:.0%}",
                str(row["first_try"]),
                str(row["mean_attempts"]),
                f"{row['mean_duration']}s",
                str(row["correct"]),
                str(row["wrong_intent"]),
                str(row["implementation_error"]),
                str(row["invalid"]),
                f"{row['pre']:.2f}",
                f"{row['post']:.2f}",
            )
        )
    widths = [max(_width(row[i]) for row in rows) for i in range(len(rows[0]))]
    lines = ["  ".join(_pad(cell, widths[i]) for i, cell in enumerate(rows[0]))]
    lines.append("  ".join("-" * widths[i] for i in range(len(rows[0]))))
    for row in rows[1:]:
        lines.append("  ".join(_pad(cell, widths[i]) for i, cell in enumerate(row)))
    return "\n".join(lines)


def _width(text: str) -> int:
    return sum(2 if ord(ch) > 0x2E80 else 1 for ch in str(text))


def _pad(text: str, width: int) -> str:
    text = str(text)
    return text + " " * max(0, width - _width(text))


HEADERS = ("任务", "结果", "尝试", "澄清", "改动行", "命中", "耗时")
TASK_HEADERS = ("任务", "分类", "通过", "平均尝试", "平均改动", "命中", "平均耗时")


def aggregate_by_task(results: list[RunResult]) -> list[dict]:
    """按任务聚合多 seed：论文表要的是均值与通过分布，不是逐次流水。"""
    groups: dict[str, list[RunResult]] = {}
    for item in results:
        groups.setdefault(item.task_id, []).append(item)

    rows: list[dict] = []
    for task_id, items in groups.items():
        runs = len(items)
        rows.append(
            {
                "task_id": task_id,
                "category": items[0].category,
                "runs": runs,
                "passes": sum(1 for item in items if item.succeeded),
                "attempts": round(sum(item.attempts for item in items) / runs, 2),
                "changed_lines": round(sum(item.changed_lines for item in items) / runs, 1),
                "hit_rate": sum(1 for item in items if item.hit_expected) / runs,
                "duration": round(sum(item.duration for item in items) / runs, 1),
            }
        )
    return rows


def render_table(results: list[RunResult]) -> str:
    multi_seed = len({item.task_id for item in results}) < len(results)
    rows = [TASK_HEADERS if multi_seed else HEADERS]
    if multi_seed:
        for row in aggregate_by_task(results):
            rows.append(
                (
                    row["task_id"],
                    row["category"],
                    f"{row['passes']}/{row['runs']}",
                    str(row["attempts"]),
                    str(row["changed_lines"]),
                    f"{row['hit_rate']:.0%}",
                    f"{row['duration']}s",
                )
            )
    else:
        for item in results:
            rows.append(
                (
                    item.task_id,
                    "成功" if item.succeeded else "失败",
                    str(item.attempts),
                    str(item.clarify_rounds),
                    str(item.changed_lines),
                    "是" if item.hit_expected else "否",
                    f"{item.duration}s",
                )
            )
    widths = [max(_width(row[i]) for row in rows) for i in range(len(rows[0]))]
    lines = ["  ".join(_pad(cell, widths[i]) for i, cell in enumerate(rows[0]))]
    lines.append("  ".join("-" * widths[i] for i in range(len(rows[0]))))
    for row in rows[1:]:
        lines.append("  ".join(_pad(cell, widths[i]) for i, cell in enumerate(row)))
    return "\n".join(lines)


def write_report(
    results: list[RunResult],
    opts: EvalOptions,
    provider_label: str,
    run_id: str,
) -> Path:
    stats = summarize(results)
    by_category: dict[str, list[RunResult]] = {}
    for item in results:
        by_category.setdefault(item.category, []).append(item)

    lines = [
        f"# 评测报告 {run_id}",
        "",
        f"- 策略：`{opts.strategy}`",
        f"- 模型：`{provider_label}`",
        f"- 种子：{opts.seeds}",
        "- 执行预算："
        f"尝试 ≤{opts.max_attempts} · 只读 ≤{opts.max_reads} · "
        f"上下文 {opts.context_chars} 字符 · 单次输出 ≤{opts.max_tokens} token",
        f"- 任务数：{len({item.task_id for item in results})} · 运行次数：{stats['total']}",
        f"- 成功率：{stats['success_rate']:.1%}（{stats.get('success', 0)}/{stats['total']}）",
        f"- 平均尝试：{stats['mean_attempts']}",
        f"- 平均澄清轮数：{stats['mean_clarify']}",
        f"- 平均改动行数：{stats['mean_changed_lines']}",
        f"- 平均耗时：{stats['mean_duration']}s",
        f"- 命中期望文件：{stats['hit_rate']:.1%}",
        f"- 平均意图熵：{stats['mean_intent_entropy']}",
        f"- 平均意图不确定度：{stats['mean_intent_uncertainty']}",
        f"- 提问率：{stats['ask_rate']:.1%}",
        f"- 问前未解决：{stats['mean_pre_unresolved']} · 问后未解决：{stats['mean_post_unresolved']}",
        f"- 隐藏意图正确率：{stats['intent_accuracy']:.1%}（{stats['dual_runs']} 次双意图运行）",
        f"- 双意图标签：A={stats['intent_labels']['A']} · B={stats['intent_labels']['B']}",
        f"- 首次尝试成功率：{stats['first_try_rate']:.1%}（{stats['first_try_success']}/{stats['total']}）",
        "",
        "## 分类汇总",
        "",
        "| 分类 | 任务 | 成功率 | 平均尝试 |",
        "| --- | --- | --- | --- |",
    ]
    for category, items in sorted(by_category.items()):
        sub = summarize(items)
        lines.append(
            f"| {category} | {sub['total']} | {sub['success_rate']:.1%} | {sub['mean_attempts']} |"
        )

    lines += ["", "## 逐任务", "", "```text", render_table(results), "```", ""]

    if any(item.condition for item in results):
        lines += [
            "## 澄清策略与四象限",
            "",
            "猜对意图＝A 过 B 败；猜错意图＝A 败 B 过；"
            "实现错误＝双败；夹具无效＝双过。",
            "",
            "```text",
            render_dual_table(results),
            "```",
            "",
        ]

    failures = [item for item in results if not item.succeeded]
    if failures:
        lines += ["## 失败明细", ""]
        for item in failures:
            reason = item.error or "未知原因"
            lines.append(f"- `{item.task_id}`（seed {item.seed}）：{reason}")
        lines.append("")
    path = opts.run_dir / "summary.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path
