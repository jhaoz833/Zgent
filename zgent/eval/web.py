from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

RUN_ID = re.compile(r"^[A-Za-z0-9_-]+$")


def _mean(values: list[float]) -> float:
    return round(sum(values) / len(values), 3) if values else 0.0


def _phase(run_id: str) -> str:
    if run_id.startswith("v3"):
        return "意图基准"
    if run_id.startswith("e2"):
        return "构念审计"
    if run_id.startswith("e1"):
        return "校准与复测"
    if run_id.startswith("baseline"):
        return "工程基线"
    return "冒烟与探索"


def _metadata(run_dir: Path) -> dict[str, str]:
    path = run_dir / "summary.md"
    if not path.is_file():
        return {}
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        match = re.match(r"-\s*([^：]+)：`?([^`]+)`?", line.strip())
        if match:
            values[match.group(1).strip()] = match.group(2).strip()
    return values


def _read_results(run_dir: Path) -> tuple[list[dict[str, Any]], list[str]]:
    path = run_dir / "results.jsonl"
    if not path.is_file():
        return [], ["缺少 results.jsonl"]
    rows: list[dict[str, Any]] = []
    errors: list[str] = []
    for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            errors.append(f"第 {number} 行 JSON 损坏：{exc.msg}")
            continue
        if isinstance(row, dict):
            rows.append(row)
    if not rows:
        errors.append("没有可读取的运行记录")
    return rows, errors


def _task_detail(run_dir: Path, row: dict[str, Any]) -> dict[str, Any]:
    raw = str(row.get("task_dir") or "")
    name = Path(raw).name
    if not name:
        return {}
    path = run_dir / "tasks" / name / "task.json"
    if not path.is_file():
        return {}
    try:
        task = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    investigation = [
        {
            "tool": item.get("tool", ""),
            "path": (item.get("args") or {}).get("path", ""),
            "ok": bool(item.get("ok")),
        }
        for item in task.get("investigation", [])
        if isinstance(item, dict)
    ]
    return {
        "intent": task.get("intent") or {},
        "investigation": investigation,
        "execution": {
            key: (task.get("execution") or {}).get(key)
            for key in ("sandbox", "test_command", "test_detail", "write_guard_detail")
        },
        "proposal": task.get("proposal") or {},
    }


def _warnings(rows: list[dict[str, Any]], strategy: str) -> list[str]:
    warnings: list[str] = []
    dual = [row for row in rows if row.get("dual_id")]
    if dual:
        labels = Counter(str(row.get("expected_intent") or "未标注") for row in dual)
        if set(labels) != {"A", "B"} or max(labels.values()) > len(dual) * 0.67:
            distribution = "、".join(f"{key}={value}" for key, value in sorted(labels.items()))
            warnings.append(f"隐藏意图标签不均衡：{distribution}，当前结果不能估计完整澄清收益。")
        wrong = sum(row.get("intent_outcome") == "wrong_intent" for row in dual)
        if wrong == 0:
            warnings.append("双意图运行没有出现猜错意图，基准可能过于容易或模型先验过强。")
        if any(row.get("intent_outcome") == "invalid_fixture" for row in dual):
            warnings.append("存在双意图夹具同时通过 A/B，需检查测试区分度。")
    if strategy == "no-ask" and dual and all(row.get("intent_correct") for row in dual):
        warnings.append("no-ask 全部猜对，无法形成澄清策略的有效对照。")
    return warnings


def _summarize(rows: list[dict[str, Any]], strategy: str) -> dict[str, Any]:
    total = len(rows)
    success = sum(bool(row.get("succeeded")) for row in rows)
    first_try = sum(
        1 for row in rows
        if row.get("succeeded") and int(row.get("attempts") or 0) <= 1
    )
    dual = [row for row in rows if row.get("dual_id")]
    labels = Counter(str(row.get("expected_intent") or "") for row in dual)
    categories: dict[str, dict[str, Any]] = {}
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[str(row.get("category") or "未分类")].append(row)
    for category, items in sorted(grouped.items()):
        passed = sum(bool(item.get("succeeded")) for item in items)
        categories[category] = {
            "runs": len(items),
            "success": passed,
            "success_rate": round(passed / len(items), 3),
        }
    return {
        "total_runs": total,
        "unique_tasks": len({str(row.get("task_id")) for row in rows}),
        "success": success,
        "success_rate": round(success / total, 3) if total else 0.0,
        "first_try_success": first_try,
        "first_try_rate": round(first_try / total, 3) if total else 0.0,
        "mean_attempts": _mean([float(row.get("attempts") or 0) for row in rows]),
        "mean_clarify": _mean([float(row.get("clarify_rounds") or 0) for row in rows]),
        "mean_duration": _mean([float(row.get("duration") or 0) for row in rows]),
        "ask_rate": round(sum(bool(row.get("clarify_rounds")) for row in rows) / total, 3) if total else 0.0,
        "hit_rate": round(sum(bool(row.get("hit_expected")) for row in rows) / total, 3) if total else 0.0,
        "intent_accuracy": round(sum(bool(row.get("intent_correct")) for row in dual) / len(dual), 3) if dual else 0.0,
        "intent_labels": {"A": labels.get("A", 0), "B": labels.get("B", 0)},
        "dual_runs": len(dual),
        "mean_intent_uncertainty": _mean([float(row.get("intent_uncertainty") or 0) for row in rows]),
        "categories": categories,
        "warnings": _warnings(rows, strategy),
    }


def _dual_groups(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        if row.get("condition"):
            groups[(str(row.get("condition")), str(row.get("strategy") or ""))].append(row)
    output: list[dict[str, Any]] = []
    for (condition, strategy), items in sorted(groups.items()):
        outcomes = Counter(str(item.get("intent_outcome") or "unlabeled") for item in items)
        output.append(
            {
                "condition": condition,
                "strategy": strategy,
                "runs": len(items),
                "ask_rate": round(sum(bool(item.get("clarify_rounds")) for item in items) / len(items), 3),
                "correct": outcomes["correct"],
                "wrong_intent": outcomes["wrong_intent"],
                "implementation_error": outcomes["implementation_error"],
                "invalid_fixture": outcomes["invalid_fixture"],
                "pre_unresolved": _mean([float(item.get("pre_unresolved") or 0) for item in items]),
                "post_unresolved": _mean([float(item.get("post_unresolved") or 0) for item in items]),
            }
        )
    return output


def run_summary(run_dir: Path) -> dict[str, Any]:
    rows, errors = _read_results(run_dir)
    metadata = _metadata(run_dir)
    strategies = Counter(str(row.get("strategy") or "unknown") for row in rows)
    strategy = next(iter(strategies), metadata.get("策略", "unknown"))
    modified = datetime.fromtimestamp((run_dir / "results.jsonl").stat().st_mtime).isoformat(timespec="seconds")
    return {
        "id": run_dir.name,
        "phase": _phase(run_dir.name),
        "strategy": strategy,
        "model": metadata.get("模型", "未记录"),
        "modified_at": modified,
        "read_errors": errors,
        **_summarize(rows, strategy),
    }


def list_runs(runs_root: Path) -> dict[str, Any]:
    if not runs_root.is_dir():
        return {"runs": [], "source": str(runs_root), "notes": ["评测目录尚不存在。"]}
    runs = [run_summary(path) for path in runs_root.iterdir() if path.is_dir() and (path / "results.jsonl").is_file()]
    runs.sort(key=lambda item: item["modified_at"], reverse=True)
    return {
        "runs": runs,
        "source": str(runs_root),
        "notes": [
            "数据为只读快照，刷新页面可重新载入最新结果。",
            "报告中的 seed 当前表示重复编号，不是传给模型提供方的随机种子。",
        ],
    }


def run_detail(runs_root: Path, run_id: str) -> dict[str, Any] | None:
    if not RUN_ID.fullmatch(run_id):
        return None
    run_dir = runs_root / run_id
    if not run_dir.is_dir() or not (run_dir / "results.jsonl").is_file():
        return None
    rows, errors = _read_results(run_dir)
    metadata = _metadata(run_dir)
    strategies = Counter(str(row.get("strategy") or "unknown") for row in rows)
    strategy = next(iter(strategies), metadata.get("策略", "unknown"))
    enriched: list[dict[str, Any]] = []
    for row in rows:
        enriched.append({**row, "task": _task_detail(run_dir, row)})
    analysis_path = run_dir / "analysis.md"
    return {
        **run_summary(run_dir),
        "read_errors": errors,
        "results": enriched,
        "dual_groups": _dual_groups(rows),
        "analysis": analysis_path.read_text(encoding="utf-8", errors="replace") if analysis_path.is_file() else "",
    }
