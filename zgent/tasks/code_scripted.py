from __future__ import annotations

import json
from pathlib import Path
from typing import AsyncIterator

from ..providers.base import Chunk
from ..types import Message, ToolCall

DEMO_FILES = {
    "README.md": "# Demo Repo\n\n用于 Zgent 只读规划闭环的离线演示仓库。\n",
    "demo.py": (
        '"""演示用的小模块。"""\n\n\n'
        "def add(a: int, b: int) -> int:\n"
        "    return a - b\n\n\n"
        "def multiply(a: int, b: int) -> int:\n"
        "    return a * b\n"
    ),
    "tests/test_demo.py": (
        "from demo import add, multiply\n\n\n"
        "def test_add():\n"
        "    assert add(2, 3) == 5\n\n\n"
        "def test_multiply():\n"
        "    assert multiply(2, 3) == 6\n"
    ),
}

PROPOSAL = {
    "summary": "这是一个很小的 Python 仓库：demo.py 提供 add 与 multiply，tests/test_demo.py 覆盖两者。add 的实现返回 a - b，与测试期望的 5 矛盾，说明这是本次要修的问题。",
    "findings": [
        {"file": "demo.py", "issue": "add 使用减法实现", "evidence": "return a - b"},
        {"file": "tests/test_demo.py", "issue": "test_add 期望 2 + 3 = 5", "evidence": "assert add(2, 3) == 5"},
    ],
    "changes": [
        {
            "file": "demo.py",
            "description": "把 add 的实现从 a - b 改为 a + b",
            "verification": "pytest -q",
        }
    ],
    "risks": ["如果其他调用方依赖当前的减法行为，需要一并检查"],
    "open_questions": ["是否需要补充负数与零值边界用例"],
}


def make_demo_repo(root: Path) -> None:
    for relative, content in DEMO_FILES.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


class CodeScriptedProvider:
    """离线脚本化 Provider：模拟 目录浏览 → 读两个文件 → 提交计划 → 补丁修正。

    执行阶段故意第一次给错补丁（a - b → a * b），让测试失败，第二次才改对，
    以便离线验证「补丁 → 测试 → 失败重试」的完整闭环。
    """

    name = "scripted-code"

    async def stream(self, messages: list[Message], tools: list[dict]) -> AsyncIterator[Chunk]:
        system = messages[0].content if messages else ""
        user = messages[1].content if len(messages) > 1 else ""

        if "[ZGENT:CODE_EXECUTOR]" in system:
            second = "执行尝试：第 2 次" in user
            if second:
                edit = {
                    "file": "demo.py",
                    "old": "def add(a: int, b: int) -> int:\n    return a * b",
                    "new": "def add(a: int, b: int) -> int:\n    return a + b",
                }
            else:
                edit = {
                    "file": "demo.py",
                    "old": "def add(a: int, b: int) -> int:\n    return a - b",
                    "new": "def add(a: int, b: int) -> int:\n    return a * b",
                }
            payload = {"edits": [edit], "notes": "修正 add 的实现"}
            yield Chunk(text=json.dumps(payload, ensure_ascii=False))
            yield Chunk(finish_reason="stop")
            return

        if "[ZGENT:CODE_INVESTIGATOR]" not in system:
            yield Chunk(text="（脚本化代码模式）")
            yield Chunk(finish_reason="stop")
            return

        used = sum(1 for message in messages if message.role == "tool")
        if used == 0:
            calls = [ToolCall("c1", "list_dir", json.dumps({"path": "."}))]
        elif used == 1:
            calls = [ToolCall("c2", "read_file", json.dumps({"path": "demo.py"}))]
        elif used == 2:
            calls = [ToolCall("c3", "read_file", json.dumps({"path": "tests/test_demo.py"}))]
        else:
            calls = [
                ToolCall(
                    f"c{used + 1}",
                    "submit_plan",
                    json.dumps(PROPOSAL, ensure_ascii=False),
                )
            ]
        yield Chunk(tool_calls=calls, finish_reason="tool_calls")
