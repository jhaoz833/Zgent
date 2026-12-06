from __future__ import annotations

from pathlib import Path

import pytest

from zgent.memory.evidence import EvidenceStore
from zgent.skills import Skill, select_skill


def test_evidence_store_persists_and_searches_chinese(tmp_path):
    store = EvidenceStore(tmp_path)
    store.add("s1", "杭州今天的天气是晴天", "weather", tags=["杭州", "天气"])
    store.add("s1", "Python 测试通过了", "pytest", tags=["python"])

    reloaded = EvidenceStore(tmp_path)
    assert len(reloaded.load("s1")) == 2
    found = reloaded.search("s1", "杭州天气", limit=1)
    assert len(found) == 1
    assert found[0].source == "weather"
    assert "晴天" in found[0].text


def test_evidence_store_rejects_unsafe_session_id(tmp_path):
    store = EvidenceStore(tmp_path)
    with pytest.raises(ValueError):
        store.path("../escape")


def test_skill_selection_uses_description_and_body():
    tutor = Skill("tutor", "学习数学", "分步讲解并给出例子", Path("tutor/SKILL.md"))
    play = Skill("play", "陪玩", "玩游戏和讲故事", Path("play/SKILL.md"))
    skills = {"tutor": tutor, "play": play}

    selection = select_skill(skills, "帮我学习数学")
    assert selection is not None
    assert selection.skill.name == "tutor"
    assert selection.score > 0
    assert select_skill(skills, "zzzz qqqq") is None
