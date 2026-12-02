from __future__ import annotations

import pytest

from zgent.intent import analyze_intent, decide_clarification
from zgent.intent.state import IntentState
from zgent.tasks.code import build_code_input
from zgent.tasks.models import Task, TaskSpec


def test_state_probabilities_are_normalized():
    state = analyze_intent("修一下 slugify 下划线的问题", "", [], [], 2)

    assert set(state.dimensions) == {
        "change_kind",
        "target",
        "change",
        "verification",
        "scope",
    }
    for dimension in state.dimensions.values():
        assert sum(dimension.probs.values()) == pytest.approx(1.0)


def test_missing_verification_triggers_clarification():
    state = analyze_intent("修复 add 的返回值", "", [], [], 2)

    decision = decide_clarification(state)

    assert decision is not None
    assert decision.dimension == "verification"
    assert decision.gain >= 0.5


def test_known_verification_does_not_ask_verification():
    state = analyze_intent("修复 add 的返回值", "pytest -q", [], [], 2)

    decision = decide_clarification(state)

    assert decision is None or decision.dimension != "verification"


def test_named_target_reduces_target_uncertainty():
    named = analyze_intent(
        "修 pylib/text.py 里的 slugify 下划线问题",
        known_files=["pylib/text.py"],
    )
    vague = analyze_intent("生成链接时处理不对", known_files=["pylib/text.py"])

    assert named.top_of("target") == "resolved"
    assert vague.top_of("target") == "unresolved"
    assert vague.uncertainty("target") > named.uncertainty("target")


def test_change_specified_detection():
    explicit = analyze_intent("下划线应该转成连字符")
    vague = analyze_intent("生成链接时处理不对")

    assert explicit.top_of("change") == "specified"
    assert vague.top_of("change") == "unspecified"


def test_unresolved_mass_reflects_missing_information():
    v1 = analyze_intent(
        "pylib/text.py 的 slugify 保留了下划线，应该转成连字符",
        "pytest -q",
        known_files=["pylib/text.py"],
    )
    v2 = analyze_intent(
        "生成链接时处理不对",
        "pytest -q",
        known_files=["pylib/text.py"],
    )
    v3 = analyze_intent(
        "pylib/text.py 的 slugify 保留了下划线，应该转成连字符",
        "",
        known_files=["pylib/text.py"],
    )

    assert v2.overall_unresolved() > v1.overall_unresolved()
    assert v3.overall_unresolved() > v1.overall_unresolved()


def test_clarification_can_target_allowed_dimension():
    state = analyze_intent("生成链接时处理不对", known_files=["pylib/text.py"])

    decision = decide_clarification(state, allowed=("target",))

    assert decision is not None
    assert decision.dimension == "target"


def test_v2_pilot_has_three_variants_per_base():
    from zgent.eval.tasks import PILOT_VARIANTS, tasks_for_suite

    assert len(PILOT_VARIANTS) == 18
    bases = {task.base_id for task in PILOT_VARIANTS}
    assert len(bases) == 6
    for base in bases:
        variants = {task.variant for task in PILOT_VARIANTS if task.base_id == base}
        assert variants == {"v1", "v2", "v3"}
    assert len(tasks_for_suite("v2-pilot")) == 18


def test_entropy_is_bounded():
    state = analyze_intent("修一下", "", [], [], 2)

    for name in state.dimensions:
        assert 0.0 <= state.uncertainty(name) <= 1.0
    assert 0.0 <= state.overall() <= 1.0


def test_state_roundtrip_preserves_overall():
    state = analyze_intent("修复 add 的返回值", "", [], [], 2)

    restored = IntentState.from_dict(state.to_dict())

    assert restored.overall() == pytest.approx(state.overall(), abs=1e-6)
    assert restored.top_of("verification") == state.top_of("verification")


def test_prompt_block_mentions_dimensions():
    state = analyze_intent("修复 add 的返回值", "", [], [], 2)

    block = state.as_prompt_block()

    assert "意图状态" in block
    assert "改动类型" in block
    assert "验证方式" in block


def test_build_code_input_includes_intent_block():
    task = Task(id="t1", spec=TaskSpec(goal="修一下"))

    text = build_code_input(task, "repo", "pytest -q", "意图状态（测试）")

    assert "意图状态（测试）" in text
    assert "仓库快照" in text


def test_task_roundtrip_keeps_intent():
    task = Task(id="t1", spec=TaskSpec(goal="修一下"), intent={"state": {"overall": 0.3}})

    assert Task.from_dict(task.to_dict()).intent == task.intent
