from __future__ import annotations

import json

import pytest

from zgent.eval.analyze import _pearson, _spearman, analyze, render


def _write_run(tmp_path, count: int = 12):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    rows = []
    for index in range(count):
        failed = index < count // 2
        task_dir = run_dir / "tasks" / f"t{index}"
        task_dir.mkdir(parents=True)
        entropy = 0.9 if failed else 0.1
        state = {
            "overall": entropy,
            "dimensions": {
                "change_kind": {"name": "change_kind", "entropy": entropy, "top": "bug_fix"},
                "verification": {"name": "verification", "entropy": 0.4, "top": "known"},
            },
        }
        (task_dir / "task.json").write_text(
            json.dumps(
                {
                    "intent": {
                        "state": state,
                        "history": [
                            {"stage": "pre_plan", "state": state},
                            {"stage": "post_investigation", "state": state},
                        ],
                    }
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        rows.append(
            {
                "task_id": f"t{index}",
                "task_dir": str(task_dir),
                "succeeded": not failed,
                "hit_expected": not failed,
                "attempts": 1,
            }
        )
    (run_dir / "results.jsonl").write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
        encoding="utf-8",
    )
    return run_dir


def test_analyze_detects_entropy_signal(tmp_path):
    stats = analyze(_write_run(tmp_path))

    assert stats["tasks"] == 12
    assert stats["gate_passed"] is True
    pre = next(item for item in stats["correlations"] if item["name"].startswith("pre_plan"))
    assert pre["rho"] == pytest.approx(1.0)


def test_render_contains_sections(tmp_path):
    report = render(analyze(_write_run(tmp_path)))

    assert "# E1 意图校准分析" in report
    assert "## 相关性" in report
    assert "## Gate 判定" in report
    assert "通过" in report


def test_analyze_requires_intent(tmp_path):
    run_dir = tmp_path / "empty"
    run_dir.mkdir()
    (run_dir / "results.jsonl").write_text(
        json.dumps({"task_id": "t1", "task_dir": "", "succeeded": True}) + "\n",
        encoding="utf-8",
    )

    with pytest.raises(RuntimeError):
        analyze(run_dir)


def test_correlation_helpers():
    assert _pearson([1, 2, 3], [1, 2, 3]) == pytest.approx(1.0)
    assert _pearson([1, 1, 1], [1, 2, 3]) == 0.0
    assert _spearman([1, 2, 3], [3, 2, 1]) == pytest.approx(-1.0)
