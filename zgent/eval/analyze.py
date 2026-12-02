"""E1 校准分析：意图不确定度是否真的能预测任务结果。

只读 results.jsonl 与各任务的 task.json，不重新调用模型。
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import sys
from pathlib import Path
from typing import Any, Callable

RNG_SEED = 20261126
BOOTSTRAP_ROUNDS = 2000
CORR_FLOOR = 0.2


def _load_rows(run_dir: Path) -> list[dict[str, Any]]:
    path = run_dir / "results.jsonl"
    if not path.exists():
        raise FileNotFoundError(f"找不到结果文件：{path}")
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        task_path = Path(str(row.get("task_dir") or "")) / "task.json"
        if task_path.is_file():
            try:
                row["intent"] = json.loads(task_path.read_text(encoding="utf-8")).get("intent") or {}
            except json.JSONDecodeError:
                row["intent"] = {}
        else:
            row["intent"] = {}
        rows.append(row)
    return rows


def _state_at(intent: dict[str, Any], stage: str) -> dict[str, Any]:
    for item in reversed(intent.get("history") or []):
        if item.get("stage") == stage:
            return item.get("state") or {}
    return intent.get("state") or {}


def _pearson(xs: list[float], ys: list[float]) -> float:
    if len(xs) != len(ys) or len(xs) < 2:
        return 0.0
    mean_x = statistics.fmean(xs)
    mean_y = statistics.fmean(ys)
    dx = [x - mean_x for x in xs]
    dy = [y - mean_y for y in ys]
    sx = sum(value * value for value in dx)
    sy = sum(value * value for value in dy)
    if sx <= 0 or sy <= 0:
        return 0.0
    return sum(a * b for a, b in zip(dx, dy)) / (sx * sy) ** 0.5


def _ranks(values: list[float]) -> list[float]:
    order = sorted(range(len(values)), key=lambda index: values[index])
    ranks = [0.0] * len(values)
    position = 0
    while position < len(order):
        end = position
        while end + 1 < len(order) and values[order[end + 1]] == values[order[position]]:
            end += 1
        average = (position + end) / 2.0 + 1.0
        for index in range(position, end + 1):
            ranks[order[index]] = average
        position = end + 1
    return ranks


def _spearman(xs: list[float], ys: list[float]) -> float:
    return _pearson(_ranks(xs), _ranks(ys))


def _bootstrap(
    xs: list[float],
    ys: list[float],
    fn: Callable[[list[float], list[float]], float],
) -> tuple[float, float]:
    if len(xs) < 4:
        return (0.0, 0.0)
    rng = random.Random(RNG_SEED)
    values: list[float] = []
    for _ in range(BOOTSTRAP_ROUNDS):
        indexes = [rng.randrange(len(xs)) for _ in xs]
        sample_x = [xs[index] for index in indexes]
        sample_y = [ys[index] for index in indexes]
        values.append(fn(sample_x, sample_y))
    values.sort()
    low = values[int(0.025 * len(values))]
    high = values[int(0.975 * len(values)) - 1]
    return (low, high)


def _mean_sd(values: list[float]) -> tuple[float, float]:
    if not values:
        return (0.0, 0.0)
    return (statistics.fmean(values), statistics.pstdev(values))


def _fmt(value: float) -> str:
    return f"{value:.3f}"


def _corr_block(
    name: str,
    xs: list[float],
    ys: list[float],
) -> dict[str, Any]:
    rho = _spearman(xs, ys)
    low, high = _bootstrap(xs, ys, _spearman)
    return {"name": name, "rho": rho, "ci": (low, high), "n": len(xs)}


def analyze(run_dir: Path) -> dict[str, Any]:
    rows = _load_rows(run_dir)
    usable = [row for row in rows if _state_at(row["intent"], "pre_plan")]
    if not usable:
        raise RuntimeError("结果里没有 intent 状态，确认这次运行是否包含意图内核")

    pre: list[float] = []
    post: list[float] = []
    failed: list[float] = []
    hit: list[float] = []
    dimension_values: dict[str, list[float]] = {}

    for row in usable:
        pre_state = _state_at(row["intent"], "pre_plan")
        post_state = _state_at(row["intent"], "post_investigation") or pre_state
        pre.append(float(pre_state.get("overall_unresolved", pre_state.get("overall")) or 0.0))
        post.append(float(post_state.get("overall_unresolved", post_state.get("overall")) or 0.0))
        failed.append(0.0 if row.get("succeeded") else 1.0)
        hit.append(1.0 if row.get("hit_expected") else 0.0)
        for name, item in (post_state.get("dimensions") or {}).items():
            value = float(item.get("unresolved", item.get("entropy", 0.0)) or 0.0)
            dimension_values.setdefault(name, []).append(value)

    success_pre = [value for value, flag in zip(pre, failed) if flag == 0]
    failure_pre = [value for value, flag in zip(pre, failed) if flag == 1]
    success_post = [value for value, flag in zip(post, failed) if flag == 0]
    failure_post = [value for value, flag in zip(post, failed) if flag == 1]

    correlations = [
        _corr_block("pre_plan 不确定度 → 失败", pre, failed),
        _corr_block("post_investigation 不确定度 → 失败", post, failed),
        _corr_block("post_investigation 不确定度 → 命中", post, hit),
    ]
    for name, values in sorted(dimension_values.items()):
        if len(values) == len(failed):
            correlations.append(_corr_block(f"{name} 不确定度 → 失败", values, failed))

    bins = []
    for label, low, high in (
        ("低 (<0.33)", 0.0, 0.33),
        ("中 (0.33-0.66)", 0.33, 0.66),
        ("高 (>=0.66)", 0.66, 1.01),
    ):
        indexes = [index for index, value in enumerate(post) if low <= value < high]
        if not indexes:
            continue
        failures = sum(1 for index in indexes if failed[index] == 1)
        bins.append(
            {
                "label": label,
                "tasks": len(indexes),
                "failures": failures,
                "rate": failures / len(indexes),
            }
        )

    dimension_corr = [item for item in correlations if " 不确定度 → 失败" in item["name"]]
    passed = any(
        abs(item["rho"]) >= CORR_FLOOR and (item["ci"][0] > 0 or item["ci"][1] < 0)
        for item in dimension_corr
    )

    return {
        "run": run_dir.name,
        "tasks": len(usable),
        "success": sum(1 for value in failed if value == 0),
        "pre_mean": _mean_sd(pre),
        "post_mean": _mean_sd(post),
        "success_pre": _mean_sd(success_pre),
        "failure_pre": _mean_sd(failure_pre),
        "success_post": _mean_sd(success_post),
        "failure_post": _mean_sd(failure_post),
        "correlations": correlations,
        "bins": bins,
        "gate_passed": passed,
    }


def render(stats: dict[str, Any]) -> str:
    lines = [
        f"# E1 意图校准分析 {stats['run']}",
        "",
        f"- 任务数：{stats['tasks']}",
        f"- 成功：{stats['success']}（{stats['success'] / max(1, stats['tasks']):.1%}）",
        "",
        "## 不确定度与结果",
        "",
        "| 口径 | 成功组均值 | 失败组均值 |",
        "| --- | --- | --- |",
        f"| 规划前 | {_fmt(stats['success_pre'][0])} | {_fmt(stats['failure_pre'][0])} |",
        f"| 调查后 | {_fmt(stats['success_post'][0])} | {_fmt(stats['failure_post'][0])} |",
        "",
        "## 相关性（Spearman）",
        "",
        "| 关系 | rho | bootstrap 95% CI | n |",
        "| --- | --- | --- | --- |",
    ]
    for item in stats["correlations"]:
        low, high = item["ci"]
        lines.append(
            f"| {item['name']} | {_fmt(item['rho'])} | [{_fmt(low)}, {_fmt(high)}] | {item['n']} |"
        )

    lines += [
        "",
        "## 分箱（调查后总体不确定度）",
        "",
        "| 区间 | 任务数 | 失败数 | 失败率 |",
        "| --- | --- | --- | --- |",
    ]
    for item in stats["bins"]:
        lines.append(
            f"| {item['label']} | {item['tasks']} | {item['failures']} | {item['rate']:.1%} |"
        )

    lines += [
        "",
        "## Gate 判定",
        "",
        f"- 结论：{'通过' if stats['gate_passed'] else '未通过'}",
        f"- 规则：任一维度 |rho| ≥ {CORR_FLOOR} 且 95% CI 不跨 0",
        "",
        "## 限制",
        "",
        "- 单 seed、21 条任务，相关系数不稳定，只能作为方向性证据。",
        "- `hit_expected` 只是意图正确性的代理，不等于真实意图。",
        "- 这里统计的是“未解决概率”（unknown/unresolved/unspecified），不是分布熵；",
        "  二值状态用熵会出现 0.9/0.1 与 0.1/0.9 同值的问题。",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass

    parser = argparse.ArgumentParser(prog="zgent eval-analyze", description="分析意图校准结果")
    parser.add_argument("run", help="运行 ID，或 .zgent/eval/runs 下的目录名")
    parser.add_argument("--root", default=".zgent/eval/runs", help="运行目录根路径")
    args = parser.parse_args(argv)

    run_dir = Path(args.run)
    if not run_dir.is_dir():
        run_dir = Path(args.root) / args.run
    if not run_dir.is_dir():
        print(f"找不到运行目录：{args.run}")
        return 2

    stats = analyze(run_dir)
    report = render(stats)
    path = run_dir / "analysis.md"
    path.write_text(report, encoding="utf-8")
    print(report)
    print(f"报告：{path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
