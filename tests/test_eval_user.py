from __future__ import annotations

from zgent.eval.dual import fixture_by_id
from zgent.eval.tasks import SUITE, tasks_for_suite
from zgent.eval.user import SimulatedUser


def _task():
    return next(item for item in SUITE if item.id == "text-slug")


def test_simulated_user_answers_verification_with_task_command():
    task = _task()
    user = SimulatedUser(task)

    assert user.answer("verification") == task.test
    assert user.answer("intent") == task.intent
    assert user.answer("unknown") == ""


def test_simulated_user_does_not_volunteer_information():
    task = _task()
    user = SimulatedUser(task)

    assert user.persona == "cooperative"
    assert task.test not in user.verification_question


def test_simulated_user_answers_from_run_level_hidden_intent():
    tasks = {task.id: task for task in tasks_for_suite("v3-pilot")}
    fixture = fixture_by_id("dual-slug")
    user_a = SimulatedUser(tasks["v3-dual-slug-a"])
    user_b = SimulatedUser(tasks["v3-dual-slug-b"])

    assert user_a.answer("change") == fixture.intent_a
    assert user_a.answer("intent") == fixture.intent_a
    assert user_b.answer("change") == fixture.intent_b
    assert user_b.answer("intent") == fixture.intent_b
    assert user_b.answer("change") != fixture.intent_a
