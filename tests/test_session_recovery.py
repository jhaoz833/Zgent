"""会话文件容错：单行损坏不应让整个会话打不开。"""

from __future__ import annotations

from pathlib import Path

from zgent.memory.session import Session


def test_load_skips_corrupt_lines(tmp_path: Path):
    path = tmp_path / "s.jsonl"
    path.write_text(
        '{"role": "user", "content": "第一句"}\n'
        "{ broken json\n"
        '{"role": "assistant", "content": "第二句"}\n',
        encoding="utf-8",
    )

    session = Session.load(path)

    assert [message.content for message in session.messages] == ["第一句", "第二句"]
