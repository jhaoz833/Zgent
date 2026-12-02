from __future__ import annotations

from pathlib import Path

import pytest

from zgent.eval.dual import (
    FIXTURES,
    apply_reference,
    build_agent_repo,
    build_hidden_tests,
    evaluate,
    fixture_by_id,
    run_pytest,
)


def _prepare(tmp_path, fixture_id: str):
    fixture = fixture_by_id(fixture_id)
    repo = build_agent_repo(fixture, tmp_path / "repo")
    hidden = build_hidden_tests(fixture, tmp_path / "hidden")
    return fixture, repo, hidden


@pytest.mark.parametrize("fixture_id", [item.id for item in FIXTURES])
def test_initial_code_fails_both_intents(tmp_path, fixture_id):
    fixture, repo, hidden = _prepare(tmp_path, fixture_id)

    result = evaluate(fixture, repo, hidden, "A")

    assert result["a_ok"] is False
    assert result["b_ok"] is False
    assert result["outcome"] == "implementation_error"


@pytest.mark.parametrize("fixture_id", [item.id for item in FIXTURES])
def test_reference_patch_a_only_passes_a(tmp_path, fixture_id):
    fixture, repo, hidden = _prepare(tmp_path, fixture_id)
    apply_reference(fixture, repo, "A")

    result = evaluate(fixture, repo, hidden, "A")

    assert result["a_ok"] is True
    assert result["b_ok"] is False
    assert result["verdict"] == "intent_A"
    assert result["outcome"] == "correct"


@pytest.mark.parametrize("fixture_id", [item.id for item in FIXTURES])
def test_reference_patch_b_only_passes_b(tmp_path, fixture_id):
    fixture, repo, hidden = _prepare(tmp_path, fixture_id)
    apply_reference(fixture, repo, "B")

    result = evaluate(fixture, repo, hidden, "B")

    assert result["a_ok"] is False
    assert result["b_ok"] is True
    assert result["verdict"] == "intent_B"
    assert result["outcome"] == "correct"


@pytest.mark.parametrize("fixture_id", [item.id for item in FIXTURES])
def test_evaluate_uses_run_level_expected_intent(tmp_path, fixture_id):
    fixture = fixture_by_id(fixture_id)
    for applied, run_expected in (("A", "B"), ("B", "A")):
        repo = build_agent_repo(fixture, tmp_path / f"repo-{applied}")
        hidden = build_hidden_tests(fixture, tmp_path / f"hidden-{applied}")
        apply_reference(fixture, repo, applied)

        result = evaluate(fixture, repo, hidden, run_expected)

        assert result["verdict"] == f"intent_{applied}"
        assert result["outcome"] == "wrong_intent"


def test_evaluate_rejects_unknown_expected_intent(tmp_path):
    fixture, repo, hidden = _prepare(tmp_path, "dual-slug")

    with pytest.raises(ValueError):
        evaluate(fixture, repo, hidden, "C")


@pytest.mark.parametrize("fixture_id", [item.id for item in FIXTURES])
def test_visible_smoke_test_passes_without_revealing_intent(tmp_path, fixture_id):
    fixture, repo, hidden = _prepare(tmp_path, fixture_id)

    assert run_pytest(repo, repo / "tests" / "test_smoke.py") is True
    assert not any("intent" in path.name for path in repo.rglob("*") if path.is_file())


def test_invalid_fixture_when_both_tests_pass(tmp_path):
    fixture, repo, hidden = _prepare(tmp_path, "dual-slug")
    (hidden / "test_intent_a.py").write_text("def test_a():\n    assert True\n", encoding="utf-8")
    (hidden / "test_intent_b.py").write_text("def test_b():\n    assert True\n", encoding="utf-8")

    result = evaluate(fixture, repo, hidden, "A")

    assert result["a_ok"] is True
    assert result["b_ok"] is True
    assert result["outcome"] == "invalid_fixture"


def test_hidden_tests_are_outside_agent_repo(tmp_path):
    fixture = fixture_by_id("dual-slug")
    repo = build_agent_repo(fixture, tmp_path / "repo")
    hidden = build_hidden_tests(fixture, tmp_path / "hidden")

    assert hidden.parent == tmp_path
    assert not (repo / "test_intent_a.py").exists()
    assert not (repo / "test_intent_b.py").exists()


def test_reference_patch_rejects_missing_anchor(tmp_path):
    fixture = fixture_by_id("dual-slug")
    repo = build_agent_repo(fixture, tmp_path / "repo")
    (repo / fixture.target_file).write_text("different\n", encoding="utf-8")

    with pytest.raises(ValueError):
        apply_reference(fixture, repo, "A")
