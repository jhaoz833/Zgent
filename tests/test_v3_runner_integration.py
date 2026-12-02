"""v3 端到端接线验证：不接真实模型，用脚本化 Provider 跑通「澄清 → 补丁 → 四象限」。

这不是论文实验，只是确认评测管道本身可用：
- 三种策略下澄清记录正确；
- 隐藏测试在快照之外运行，能区分猜错意图与实现错误；
- 澄清回答真的改变了最终行为意图。
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import AsyncIterator

from zgent.eval.dual import FIXTURES, build_agent_repo, build_hidden_tests
from zgent.eval.runner import EvalOptions, run_suite
from zgent.eval.tasks import tasks_for_suite
from zgent.providers.base import Chunk
from zgent.tasks.sandbox import resolve_sandbox
from zgent.types import Message, ToolCall

GOAL_PREFIX = "任务目标："
SMOKE = "python -m pytest -q tests/test_smoke.py"


def _goal_of(user: str) -> str:
    for line in user.splitlines():
        if line.startswith(GOAL_PREFIX):
            return line[len(GOAL_PREFIX) :]
    return ""


class DualScriptedProvider:
    """按任务目标分派；执行阶段只认澄清回答，没有回答就默认猜 B（错的）。"""

    name = "scripted-dual"

    def __init__(self) -> None:
        self.by_goal = {fixture.goal: fixture for fixture in FIXTURES}

    async def stream(self, messages: list[Message], tools: list[dict]) -> AsyncIterator[Chunk]:
        system = messages[0].content if messages else ""
        user = messages[1].content if len(messages) > 1 else ""
        fixture = self.by_goal.get(_goal_of(user))
        if fixture is None:
            yield Chunk(text="（未匹配到双意图夹具）")
            yield Chunk(finish_reason="stop")
            return

        if "[ZGENT:CODE_EXECUTOR]" in system:
            if fixture.intent_a in user:
                intent = "A"
            elif fixture.intent_b in user:
                intent = "B"
            else:
                intent = "B"  # 没有澄清时默认猜错，用来确认四象限可区分
            old, new = fixture.patch_a if intent == "A" else fixture.patch_b
            block = (
                f"{fixture.target_file}\n"
                f"<<<<<<< SEARCH\n{old}\n=======\n{new}\n>>>>>>> REPLACE\n"
            )
            yield Chunk(text=block)
            yield Chunk(finish_reason="stop")
            return

        used = sum(1 for message in messages if message.role == "tool")
        if used == 0:
            calls = [
                ToolCall("c1", "read_file", json.dumps({"path": fixture.target_file}))
            ]
        else:
            proposal = {
                "summary": f"读取 {fixture.target_file} 后确认这里是唯一相关实现。",
                "findings": [
                    {
                        "file": fixture.target_file,
                        "issue": "当前实现与期望行为不一致",
                        "evidence": "函数体逻辑",
                    }
                ],
                "changes": [
                    {
                        "file": fixture.target_file,
                        "description": "按用户意图调整行为",
                        "verification": SMOKE,
                    }
                ],
            }
            calls = [
                ToolCall(
                    f"c{used + 1}",
                    "submit_plan",
                    json.dumps(proposal, ensure_ascii=False),
                )
            ]
        yield Chunk(tool_calls=calls, finish_reason="tool_calls")


def _environment(tmp_path: Path):
    repos: dict[str, Path] = {}
    hidden: dict[str, Path] = {}
    for fixture in FIXTURES:
        repos[f"dual/{fixture.id}"] = build_agent_repo(
            fixture, tmp_path / "repos" / fixture.id
        )
        hidden[fixture.id] = build_hidden_tests(
            fixture, tmp_path / "hidden" / fixture.id
        )
    tasks = [task for task in tasks_for_suite("v3-pilot") if task.dual_id]
    return repos, hidden, tasks


def _run(tmp_path: Path, strategy: str):
    repos, hidden, tasks = _environment(tmp_path)
    opts = EvalOptions(
        run_dir=tmp_path / "runs" / strategy,
        strategy=strategy,
        sandbox=resolve_sandbox("local"),
        hidden_roots=hidden,
    )
    return run_suite(tasks, repos, DualScriptedProvider(), opts)


def test_no_ask_records_no_clarification_and_can_be_wrong(tmp_path: Path) -> None:
    results = _run(tmp_path, "no-ask")
    assert len(results) == len(FIXTURES) * 2
    assert Counter(item.expected_intent for item in results) == Counter(
        {"A": len(FIXTURES), "B": len(FIXTURES)}
    )
    for item in results:
        assert item.clarify_rounds == 0
        assert item.clarify_dimension == ""
        assert item.pre_unresolved == item.post_unresolved
        # 脚本化 Provider 未获澄清时猜 B：A 变体猜错，B 变体猜对
        assert item.intent_verdict == "intent_B"
        if item.expected_intent == "A":
            assert item.intent_outcome == "wrong_intent"
            assert item.intent_correct is False
        else:
            assert item.expected_intent == "B"
            assert item.intent_outcome == "correct"
            assert item.intent_correct is True
    # 平衡集合上必须出现猜错，否则基准仍然无效
    assert (
        sum(1 for item in results if item.intent_outcome == "wrong_intent")
        == len(FIXTURES)
    )


def test_always_ask_records_dimension_and_fixes_intent(tmp_path: Path) -> None:
    results = _run(tmp_path, "always-ask")
    fixtures = {fixture.id: fixture for fixture in FIXTURES}
    assert len(results) == len(FIXTURES) * 2
    for item in results:
        assert item.clarify_rounds == 1
        assert item.clarify_dimension == "change"
        assert item.clarify_answer
        fixture = fixtures[item.dual_id]
        expected_answer = (
            fixture.intent_a if item.expected_intent == "A" else fixture.intent_b
        )
        assert item.clarify_answer == expected_answer
        assert item.post_unresolved < item.pre_unresolved
        assert item.intent_verdict == f"intent_{item.expected_intent}"
        assert item.intent_outcome == "correct"
        assert item.intent_correct is True


def test_adaptive_matches_always_ask_on_ambiguous(tmp_path: Path) -> None:
    results = _run(tmp_path, "adaptive")
    assert len(results) == len(FIXTURES) * 2
    for item in results:
        assert item.clarify_rounds == 1
        assert item.clarify_dimension == "change"
        assert item.intent_verdict == f"intent_{item.expected_intent}"
        assert item.intent_outcome == "correct"


def test_results_jsonl_contains_quadrant_fields(tmp_path: Path) -> None:
    _run(tmp_path, "adaptive")
    path = tmp_path / "runs" / "adaptive" / "results.jsonl"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == len(FIXTURES) * 2
    assert Counter(row["expected_intent"] for row in rows) == Counter(
        {"A": len(FIXTURES), "B": len(FIXTURES)}
    )
    for row in rows:
        if row["expected_intent"] == "A":
            assert row["hidden_a_ok"] is True
            assert row["hidden_b_ok"] is False
            assert row["intent_verdict"] == "intent_A"
        else:
            assert row["hidden_a_ok"] is False
            assert row["hidden_b_ok"] is True
            assert row["intent_verdict"] == "intent_B"
        assert row["condition"] == "ambiguous"
        assert row["strategy"] == "adaptive"
