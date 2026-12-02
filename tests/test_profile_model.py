from __future__ import annotations

import pytest

from zgent.profile import BeliefNode, ProfileStore
from zgent.profile.model import infer


@pytest.fixture()
def store(tmp_path):
    return ProfileStore(tmp_path)


def _texts(nodes):
    return {node.text for node in nodes}


def test_single_evidence_is_not_enough(store):
    store.emit("evidence", "needed_retry", scope="project:a")
    assert infer(store) == []
    assert store.beliefs() == []


def test_repeated_evidence_becomes_inferred_belief(store):
    for _ in range(2):
        store.emit("evidence", "needed_retry", scope="project:a")
        store.emit("evidence", "failed:tests_passed", scope="project:a")

    refreshed = infer(store)
    assert len(refreshed) == 2
    assert all(node.source == "inferred" for node in refreshed)
    assert "需要多轮尝试才能通过验证" in _texts(refreshed)
    assert any("tests_passed" in text for text in _texts(refreshed))
    assert all(node.confidence > 0.4 for node in refreshed)
    assert all(node.evidence_ids for node in refreshed)


def test_stated_belief_is_never_overwritten(store):
    stated = BeliefNode.create(
        "project:a", "ability", "需要多轮尝试才能通过验证", source="stated", confidence=0.95
    )
    store.upsert(stated)
    for _ in range(3):
        store.emit("evidence", "needed_retry", scope="project:a")

    infer(store)
    node = store.find("project:a", "ability", "需要多轮尝试才能通过验证")
    assert node.source == "stated"
    assert node.confidence == pytest.approx(0.95)


def test_conflict_lowers_failure_belief_and_flags_instability(store):
    for _ in range(2):
        store.emit("confirmation", "task_passed", scope="project:a")
    for _ in range(2):
        store.emit("rejection", "task_failed", scope="project:a")

    refreshed = infer(store)
    texts = _texts(refreshed)
    assert "任务在该项目内反复失败" not in texts
    assert "该项目的任务结果不稳定" in texts


def test_confidence_decays_with_time(store):
    for _ in range(2):
        store.emit("evidence", "needed_retry", scope="project:a")

    fresh = infer(store)[0].confidence
    older = infer(store, now=store.beliefs()[0].updated_at + 14 * 86400)[0].confidence
    assert older < fresh


def test_open_questions_become_topics(store):
    for _ in range(2):
        store.emit("evidence", "open_question", scope="project:a", payload={"questions": ["要不要兼容 Python 3.9"]})

    refreshed = infer(store)
    assert any("Python 3.9" in text for text in _texts(refreshed))
