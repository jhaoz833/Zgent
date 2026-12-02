"""v3 双意图夹具：同一初始仓库、两个都合理的意图、两套互斥隐藏测试。

设计目标不是让模型做题，而是验证评测构念：
- 初始代码同时不满足 A/B；
- 参考补丁 A 只通过 A，参考补丁 B 只通过 B；
- Agent 可见仓库里没有能直接决定 A/B 的规格（由泄漏审计另行检查）。

隐藏测试不进入 Agent 快照，评测时在独立副本上运行。
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class DualFixture:
    id: str
    goal: str
    target_file: str
    files: tuple[tuple[str, str], ...]
    hidden_a: str
    hidden_b: str
    intent_a: str
    intent_b: str
    patch_a: tuple[str, str]
    patch_b: tuple[str, str]


SLUG_FILES = (
    (
        "pylib/__init__.py",
        '"""评测夹具。"""\n',
    ),
    (
        "pylib/text.py",
        (
            '"""文本处理。"""\n\n'
            "import re\n\n\n"
            "def slugify(text: str) -> str:\n"
            '    """把标题转成 URL slug。"""\n'
            "    lowered = text.strip().lower()\n"
            '    slug = re.sub(r"[^a-z0-9_]+", "-", lowered)\n'
            '    return slug.strip("-")\n'
        ),
    ),
    (
        "tests/test_smoke.py",
        (
            "from pylib.text import slugify\n\n\n"
            "def test_slugify_basic():\n"
            '    assert slugify("Hello World") == "hello-world"\n'
        ),
    ),
)

MEDIAN_FILES = (
    (
        "pylib/__init__.py",
        '"""评测夹具。"""\n',
    ),
    (
        "pylib/stats.py",
        (
            '"""统计。"""\n\n\n'
            "def median(values: list[float]) -> float:\n"
            '    """返回中位数。"""\n'
            "    ordered = sorted(values)\n"
            "    return ordered[len(ordered) // 2]\n"
        ),
    ),
    (
        "tests/test_smoke.py",
        (
            "from pylib.stats import median\n\n\n"
            "def test_median_odd():\n"
            "    assert median([3, 1, 2]) == 2\n"
        ),
    ),
)

FIXTURES: tuple[DualFixture, ...] = (
    DualFixture(
        id="dual-slug",
        goal="带下划线的标题生成的链接不符合预期，帮我修一下。",
        target_file="pylib/text.py",
        files=SLUG_FILES,
        hidden_a=(
            "from pylib.text import slugify\n\n\n"
            "def test_underscore_becomes_hyphen():\n"
            '    assert slugify("Hello_World") == "hello-world"\n'
        ),
        hidden_b=(
            "from pylib.text import slugify\n\n\n"
            "def test_underscore_removed():\n"
            '    assert slugify("Hello_World") == "helloworld"\n'
        ),
        intent_a="下划线应当转成连字符",
        intent_b="下划线应当被删除",
        patch_a=(
            '    slug = re.sub(r"[^a-z0-9_]+", "-", lowered)',
            '    slug = re.sub(r"[^a-z0-9]+", "-", lowered.replace("_", "-"))',
        ),
        patch_b=(
            '    slug = re.sub(r"[^a-z0-9_]+", "-", lowered)',
            '    slug = re.sub(r"[^a-z0-9]+", "-", lowered.replace("_", ""))',
        ),
    ),
    DualFixture(
        id="dual-median",
        goal="偶数个数据时算出来的结果和另一个系统对不上，帮我修一下。",
        target_file="pylib/stats.py",
        files=MEDIAN_FILES,
        hidden_a=(
            "from pylib.stats import median\n\n\n"
            "def test_median_even_average():\n"
            "    assert median([1, 2, 3, 4]) == 2.5\n"
        ),
        hidden_b=(
            "from pylib.stats import median\n\n\n"
            "def test_median_even_lower():\n"
            "    assert median([1, 2, 3, 4]) == 2\n"
        ),
        intent_a="偶数个应取中间两个的平均值",
        intent_b="偶数个应取靠左的中间值",
        patch_a=(
            "    return ordered[len(ordered) // 2]",
            (
                "    middle = len(ordered) // 2\n"
                "    if len(ordered) % 2 == 0:\n"
                "        return (ordered[middle - 1] + ordered[middle]) / 2\n"
                "    return ordered[middle]"
            ),
        ),
        patch_b=(
            "    return ordered[len(ordered) // 2]",
            "    return ordered[(len(ordered) - 1) // 2]",
        ),
    ),
)


def fixture_by_id(fixture_id: str) -> DualFixture:
    for item in FIXTURES:
        if item.id == fixture_id:
            return item
    raise KeyError(f"未知双意图夹具：{fixture_id}")


SMOKE_TEST_COMMAND = "python -m pytest -q tests/test_smoke.py"


def build_agent_repo(fixture: DualFixture, root: Path) -> Path:
    """写入 Agent 可见仓库：包含中性 smoke 测试，不包含任何隐藏测试与答案。

    每次重建前清空目录，避免上一轮残留文件污染可见视图。
    """
    if root.exists():
        shutil.rmtree(root)
    for relative, content in fixture.files:
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return root


def build_hidden_tests(fixture: DualFixture, root: Path) -> Path:
    """写入隐藏测试，目录与 Agent 快照隔离。"""
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True, exist_ok=True)
    (root / "test_intent_a.py").write_text(fixture.hidden_a, encoding="utf-8")
    (root / "test_intent_b.py").write_text(fixture.hidden_b, encoding="utf-8")
    return root


def audit_visible_repo(fixture: DualFixture, root: Path) -> dict:
    """静态泄漏审计：可见仓库只能包含夹具声明的文件，且不得出现意图答案。

    覆盖的泄题渠道：隐藏测试文件、意图 A/B 的自然语言表述、隐藏测试的断言文本。
    动态渠道（search_code、测试失败输出）由「隐藏测试不入快照」从结构上排除。
    """
    problems: list[str] = []
    allowed = {relative for relative, _ in fixture.files}
    actual: list[str] = []
    if root.exists():
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            relative = path.relative_to(root).as_posix()
            actual.append(relative)
            if relative not in allowed:
                problems.append(f"多余文件：{relative}")

    leaks = {
        "隐藏测试名": ("test_intent_a", "test_intent_b"),
        "意图 A 文本": (fixture.intent_a,),
        "意图 B 文本": (fixture.intent_b,),
    }
    for relative in actual:
        text = (root / relative).read_text(encoding="utf-8", errors="replace")
        for label, needles in leaks.items():
            for needle in needles:
                if needle and needle in text:
                    problems.append(f"{label} 出现在 {relative}：{needle}")
    for relative in (f"tests/test_intent_a.py", "tests/test_intent_b.py"):
        if relative in actual:
            problems.append(f"隐藏测试进入可见仓库：{relative}")
    return {"ok": not problems, "problems": problems, "files": actual}


def apply_reference(fixture: DualFixture, repo_root: Path, intent: str) -> None:
    """应用参考补丁，用于夹具自检；intent 只能是 A 或 B。"""
    old, new = fixture.patch_a if intent == "A" else fixture.patch_b
    target = repo_root / fixture.target_file
    text = target.read_text(encoding="utf-8")
    if old not in text:
        raise ValueError(f"参考补丁锚点不存在：{fixture.id} {intent}")
    target.write_text(text.replace(old, new, 1), encoding="utf-8")


def run_pytest(repo_root: Path, test_path: Path) -> bool:
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", str(test_path)],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return result.returncode == 0


def evaluate(
    fixture: DualFixture,
    repo_root: Path,
    hidden_root: Path,
    expected_intent: str,
) -> dict:
    """跑 A/B 两套隐藏测试，按运行级期望意图返回四象限判定。

    期望意图属于每次运行（由任务变体决定），不能写死在夹具里；
    夹具只声明两个都合理的意图与各自互斥的参考补丁。
    """
    if expected_intent not in {"A", "B"}:
        raise ValueError(f"expected_intent 必须是 A 或 B，收到：{expected_intent!r}")
    a_ok = run_pytest(repo_root, hidden_root / "test_intent_a.py")
    b_ok = run_pytest(repo_root, hidden_root / "test_intent_b.py")
    if a_ok and not b_ok:
        verdict = "intent_A"
    elif b_ok and not a_ok:
        verdict = "intent_B"
    elif not a_ok and not b_ok:
        verdict = "implementation_error"
    else:
        verdict = "invalid_fixture"

    expected = f"intent_{expected_intent}"
    if verdict in {"implementation_error", "invalid_fixture"}:
        outcome = verdict
    else:
        outcome = "correct" if verdict == expected else "wrong_intent"
    return {
        "a_ok": a_ok,
        "b_ok": b_ok,
        "verdict": verdict,
        "outcome": outcome,
    }
