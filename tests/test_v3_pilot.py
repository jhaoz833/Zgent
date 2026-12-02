"""v3 试点接线：双意图任务、泄漏审计、澄清策略与四象限判定。"""

from __future__ import annotations

import shutil
from collections import Counter
from pathlib import Path

import pytest

from zgent.eval.dual import (
    FIXTURES,
    apply_reference,
    audit_visible_repo,
    build_agent_repo,
    build_hidden_tests,
    evaluate,
)
from zgent.eval.fixture import build_fixture
from zgent.eval.runner import plan_clarification
from zgent.eval.tasks import tasks_for_suite
from zgent.eval.user import SimulatedUser
from zgent.workspace import Workspace


@pytest.fixture()
def workdir(tmp_path: Path) -> Path:
    return tmp_path


def _tasks() -> dict[str, object]:
    return {task.id: task for task in tasks_for_suite("v3-pilot")}


def test_v3_suite_composition() -> None:
    tasks = tasks_for_suite("v3-pilot")
    assert len(tasks) == len(FIXTURES) * 2 + 2
    dual = [task for task in tasks if task.dual_id]
    controls = [task for task in tasks if task.condition == "resolvable"]
    assert len(dual) == len(FIXTURES) * 2
    assert len(controls) == 2
    for task in dual:
        assert task.expected_intent in {"A", "B"}
        assert task.ask_allowed == ("change",)
        assert task.test, "双意图任务需要可见 smoke 验证，否则引擎不会进入执行阶段"
    for task in controls:
        assert task.expected_intent == ""
        assert task.dual_id == ""


def test_ab_variants_are_balanced() -> None:
    tasks = tasks_for_suite("v3-pilot")
    dual = [task for task in tasks if task.dual_id]
    labels = Counter(task.expected_intent for task in dual)
    assert labels == Counter({"A": len(FIXTURES), "B": len(FIXTURES)})

    for fixture in FIXTURES:
        variants = {
            task.expected_intent: task for task in dual if task.dual_id == fixture.id
        }
        assert set(variants) == {"A", "B"}
        a_task, b_task = variants["A"], variants["B"]
        assert a_task.id == f"v3-{fixture.id}-a"
        assert b_task.id == f"v3-{fixture.id}-b"
        assert a_task.intent == fixture.intent_a
        assert b_task.intent == fixture.intent_b
        for field in ("goal", "repo", "dual_id", "expect_files", "ask_allowed"):
            assert getattr(a_task, field) == getattr(b_task, field)


def test_visible_repo_has_no_leak(workdir: Path) -> None:
    for fixture in FIXTURES:
        root = build_agent_repo(fixture, workdir / fixture.id)
        report = audit_visible_repo(fixture, root)
        assert report["ok"] is True, report["problems"]
        names = set(report["files"])
        assert not any("intent_" in name for name in names)
        assert "tests/test_smoke.py" in names


def test_audit_detects_injected_answer(workdir: Path) -> None:
    fixture = FIXTURES[0]
    root = build_agent_repo(fixture, workdir / fixture.id)
    (root / "tests" / "test_leak.py").write_text(
        f"# {fixture.intent_a}\n", encoding="utf-8"
    )
    report = audit_visible_repo(fixture, root)
    assert report["ok"] is False
    assert any("多余文件" in problem for problem in report["problems"])


def test_hidden_tests_stay_outside_repo(workdir: Path) -> None:
    for fixture in FIXTURES:
        repo = build_agent_repo(fixture, workdir / "repos" / fixture.id)
        hidden = build_hidden_tests(fixture, workdir / "hidden" / fixture.id)
        assert not (repo / "test_intent_a.py").exists()
        assert (hidden / "test_intent_a.py").is_file()
        assert (hidden / "test_intent_b.py").is_file()


def test_adaptive_asks_only_when_ambiguous(workdir: Path) -> None:
    tasks = _tasks()
    dual = tasks["v3-dual-slug-a"]
    control = tasks["v3-control-slug"]

    slug_repo = build_agent_repo(FIXTURES[0], workdir / "slug")
    known = list(Workspace(slug_repo).digests())
    control_repo = build_fixture(workdir / "pylib")
    control_known = list(Workspace(control_repo).digests())

    dual_decision = plan_clarification(
        dual, known, "adaptive", SimulatedUser(dual), dual.test
    )
    assert dual_decision.asked is True
    assert dual_decision.dimension == "change"
    assert dual_decision.answer == FIXTURES[0].intent_a

    control_decision = plan_clarification(
        control, control_known, "adaptive", SimulatedUser(control), control.test
    )
    assert control_decision.asked is False


def test_no_ask_never_asks(workdir: Path) -> None:
    task = _tasks()["v3-dual-slug-a"]
    repo = build_agent_repo(FIXTURES[0], workdir / "slug")
    plan = plan_clarification(
        task, list(Workspace(repo).digests()), "no-ask", SimulatedUser(task), task.test
    )
    assert plan.asked is False


@pytest.mark.parametrize(
    "task_id,side",
    [("v3-dual-median-a", "A"), ("v3-dual-median-b", "B")],
)
def test_always_ask_answers_with_intent(workdir: Path, task_id: str, side: str) -> None:
    task = _tasks()[task_id]
    fixture = next(item for item in FIXTURES if item.id == task.dual_id)
    repo = build_agent_repo(fixture, workdir / f"median-{side}")
    plan = plan_clarification(
        task, list(Workspace(repo).digests()), "always-ask", SimulatedUser(task), task.test
    )
    assert plan.asked is True
    assert plan.dimension == "change"
    expected = fixture.intent_a if side == "A" else fixture.intent_b
    assert plan.answer == expected


@pytest.mark.parametrize("index,side", [(0, "A"), (1, "B")])
def test_hidden_tests_separate_intents(workdir: Path, index: int, side: str) -> None:
    fixture = FIXTURES[0]
    repo = build_agent_repo(fixture, workdir / f"repo-{index}")
    shutil.copytree(repo, workdir / f"repo-{index}-copy")
    work = workdir / f"repo-{index}-copy"
    hidden = build_hidden_tests(fixture, workdir / f"hidden-{index}")
    apply_reference(fixture, work, side)
    result = evaluate(fixture, work, hidden, side)
    assert result["verdict"] == f"intent_{side}"
    assert result["outcome"] == "correct"
