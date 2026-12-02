from __future__ import annotations

from zgent.eval.runner import RunResult, aggregate_by_task, render_table, summarize


def _result(task_id: str, seed: int, status: str = "succeeded", attempts: int = 1) -> RunResult:
    return RunResult(
        task_id=task_id,
        goal="修一下",
        category="文本",
        seed=seed,
        strategy="direct",
        status=status,
        attempts=attempts,
        clarify_rounds=0,
        changed_files=["a.py"],
        changed_lines=2,
        hit_expected=True,
        tests_ok=status == "succeeded",
        duration=10.0,
    )


def test_aggregate_by_task_counts_passes():
    rows = aggregate_by_task(
        [_result("t1", 1), _result("t1", 2, "failed"), _result("t1", 3, attempts=3)]
    )
    assert len(rows) == 1
    assert rows[0]["passes"] == 2
    assert rows[0]["runs"] == 3
    assert rows[0]["attempts"] == round((1 + 1 + 3) / 3, 2)


def test_render_table_aggregates_when_multi_seed():
    text = render_table([_result("t1", 1), _result("t1", 2, "failed"), _result("t1", 3)])
    assert "2/3" in text
    assert "平均尝试" in text
    assert "结果" not in text


def test_render_table_keeps_per_run_rows_for_single_seed():
    text = render_table([_result("t1", 1), _result("t2", 1, "failed")])
    assert "成功" in text
    assert "失败" in text
    assert "平均尝试" not in text


def test_summarize_handles_empty():
    stats = summarize([])
    assert stats["total"] == 0
    assert stats["success_rate"] == 0.0
