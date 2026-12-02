from __future__ import annotations

import pytest

from zgent.tasks.patch import (
    PatchError,
    apply_edits,
    changed_paths,
    parse_edits,
    parse_search_replace,
)
from zgent.workspace import Workspace


def test_parse_edits_accepts_aliases():
    edits = parse_edits({"edits": [{"path": "./a.py", "search": "x = 1", "replace": "x = 2"}]})
    assert edits[0].file == "a.py"
    assert edits[0].old == "x = 1"
    assert edits[0].new == "x = 2"


@pytest.mark.parametrize(
    "payload",
    [
        {"edits": []},
        {"edits": [{"file": "a.py", "new": "x"}]},
        {"edits": [{"file": "a.py", "old": "", "new": "x"}]},
        {"edits": [{"old": "a", "new": "b"}]},
    ],
)
def test_parse_edits_rejects_bad_payload(payload):
    with pytest.raises(PatchError):
        parse_edits(payload)


def test_apply_edits_writes_change(tmp_path):
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    workspace = Workspace(tmp_path)
    edits = parse_edits({"edits": [{"file": "a.py", "old": "x = 1", "new": "x = 2"}]})

    applied = apply_edits(workspace, edits, {"a.py"})

    assert [item[0] for item in applied] == ["a.py"]
    assert (tmp_path / "a.py").read_text(encoding="utf-8") == "x = 2\n"


def test_apply_edits_rejects_out_of_plan_file(tmp_path):
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    workspace = Workspace(tmp_path)
    edits = parse_edits({"edits": [{"file": "a.py", "old": "x = 1", "new": "x = 2"}]})

    with pytest.raises(PatchError):
        apply_edits(workspace, edits, set())
    assert (tmp_path / "a.py").read_text(encoding="utf-8") == "x = 1\n"


def test_apply_edits_rejects_non_unique_anchor(tmp_path):
    (tmp_path / "a.py").write_text("a\na\n", encoding="utf-8")
    workspace = Workspace(tmp_path)
    edits = parse_edits({"edits": [{"file": "a.py", "old": "a", "new": "b"}]})

    with pytest.raises(PatchError):
        apply_edits(workspace, edits, {"a.py"})


def test_apply_edits_rejects_noop(tmp_path):
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    workspace = Workspace(tmp_path)
    edits = parse_edits({"edits": [{"file": "a.py", "old": "x = 1", "new": "x = 1"}]})

    with pytest.raises(PatchError):
        apply_edits(workspace, edits, {"a.py"})


def test_changed_paths_detects_add_remove_change():
    before = {"a.py": "1", "b.py": "2"}
    after = {"b.py": "3", "c.py": "4"}
    assert changed_paths(before, after) == ["a.py", "b.py", "c.py"]


def test_parse_search_replace_single_block():
    text = (
        "pylib/text.py\n"
        "<<<<<<< SEARCH\n"
        '    slug = re.sub(r"[^a-z0-9_]+", "-", lowered)\n'
        "=======\n"
        '    slug = re.sub(r"[^a-z0-9]+", "-", lowered)\n'
        ">>>>>>> REPLACE\n"
    )

    edits = parse_search_replace(text)

    assert len(edits) == 1
    assert edits[0].file == "pylib/text.py"
    assert edits[0].old == '    slug = re.sub(r"[^a-z0-9_]+", "-", lowered)'
    assert edits[0].new == '    slug = re.sub(r"[^a-z0-9]+", "-", lowered)'


def test_parse_search_replace_handles_fences_and_multiple_files():
    text = (
        "```text\n"
        "a.py\n"
        "<<<<<<< SEARCH\n"
        "x = 1\n"
        "=======\n"
        "x = 2\n"
        ">>>>>>> REPLACE\n"
        "```\n"
        "b.py\n"
        "<<<<<<< SEARCH\n"
        "y = 1\n"
        "=======\n"
        "y = 3\n"
        ">>>>>>> REPLACE\n"
    )

    edits = parse_search_replace(text)

    assert [(edit.file, edit.old, edit.new) for edit in edits] == [
        ("a.py", "x = 1", "x = 2"),
        ("b.py", "y = 1", "y = 3"),
    ]


@pytest.mark.parametrize(
    "text",
    [
        "a.py\n<<<<<<< SEARCH\nx = 1\n=======\nx = 2\n",
        "a.py\nx = 1\n",
        "<<<<<<< SEARCH\nx = 1\n=======\nx = 2\n>>>>>>> REPLACE\n",
    ],
)
def test_parse_search_replace_rejects_bad_blocks(text):
    with pytest.raises(PatchError):
        parse_search_replace(text)


def test_parse_search_replace_strips_path_prefix():
    text = (
        "相对路径：pylib/text.py\n"
        "<<<<<<< SEARCH\n"
        "x = 1\n"
        "=======\n"
        "x = 2\n"
        ">>>>>>> REPLACE\n"
    )

    edits = parse_search_replace(text)

    assert edits[0].file == "pylib/text.py"


def test_parse_search_replace_uses_default_file_when_path_missing():
    """模型经常漏写块前路径；计划里只有一个可改文件时按该文件解析。"""
    text = (
        "<<<<<<< SEARCH\n"
        "x = 1\n"
        "=======\n"
        "x = 2\n"
        ">>>>>>> REPLACE\n"
    )

    edits = parse_search_replace(text, default_file="pylib/text.py")

    assert edits[0].file == "pylib/text.py"


def test_parse_search_replace_rejects_placeholder_path():
    text = (
        "relative/path.py\n"
        "<<<<<<< SEARCH\n"
        "x = 1\n"
        "=======\n"
        "x = 2\n"
        ">>>>>>> REPLACE\n"
    )

    with pytest.raises(PatchError):
        parse_search_replace(text)


def test_parse_search_replace_applies_regex_line(tmp_path):
    (tmp_path / "text.py").write_text(
        'import re\n\n\ndef slugify(text: str) -> str:\n'
        '    slug = re.sub(r"[^a-z0-9_]+", "-", text.lower())\n'
        '    return slug.strip("-")\n',
        encoding="utf-8",
    )
    workspace = Workspace(tmp_path)
    edits = parse_search_replace(
        "text.py\n"
        "<<<<<<< SEARCH\n"
        '    slug = re.sub(r"[^a-z0-9_]+", "-", text.lower())\n'
        "=======\n"
        '    slug = re.sub(r"[^a-z0-9]+", "-", text.lower())\n'
        ">>>>>>> REPLACE\n"
    )

    apply_edits(workspace, edits, {"text.py"})

    content = (tmp_path / "text.py").read_text(encoding="utf-8")
    assert "[^a-z0-9]+" in content
    assert "[^a-z0-9_]+" not in content
