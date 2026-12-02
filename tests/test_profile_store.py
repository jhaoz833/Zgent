from __future__ import annotations

import pytest

from zgent.profile import BeliefNode, ProfileStore


@pytest.fixture()
def store(tmp_path):
    return ProfileStore(tmp_path)


def test_emit_appends_signal(store):
    signal = store.emit("evidence", "task_passed", scope="project:x", task="t1", payload={"a": 1})
    assert signal["id"].startswith("s_")
    assert store.count_signals() == 1
    assert store.signals(limit=10)[0]["name"] == "task_passed"


def test_emit_rejects_unknown_kind(store):
    with pytest.raises(ValueError):
        store.emit("unknown", "x")


def test_signals_return_latest_first_slice(store):
    for index in range(5):
        store.emit("evidence", f"e{index}")
    recent = store.signals(limit=2)
    assert [item["name"] for item in recent] == ["e3", "e4"]


def test_belief_create_defaults_and_clamp():
    stated = BeliefNode.create("global", "constraint", "用 pytest 验证", source="stated")
    assert stated.source == "stated"
    assert stated.confidence == pytest.approx(0.9)
    assert stated.expires_at > stated.created_at

    inferred = BeliefNode.create("global", "topic", "喜欢例子", confidence=3)
    assert inferred.source == "inferred"
    assert inferred.confidence == 1.0


def test_belief_create_validates_type_and_text():
    with pytest.raises(ValueError):
        BeliefNode.create("global", "nope", "x")
    with pytest.raises(ValueError):
        BeliefNode.create("global", "topic", "   ")


def test_upsert_find_reject_reset(store):
    node = BeliefNode.create("project:a", "blocker", "测试总失败")
    store.upsert(node)
    assert store.find("project:a", "blocker", "测试总失败").id == node.id

    assert store.reject(node.id) is True
    assert store.beliefs()[0].status == "rejected"
    assert store.reject("h_missing") is False

    store.reset()
    assert store.beliefs() == []
    assert store.count_signals() == 0


def test_beliefs_tolerate_corrupt_file(store):
    store.root.mkdir(parents=True, exist_ok=True)
    store.beliefs_path.write_text("{not json", encoding="utf-8")
    assert store.beliefs() == []
