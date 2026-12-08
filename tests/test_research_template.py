"""研究模板：搜索后抓取数量要留出失败余量。"""

from __future__ import annotations

import json

from zgent.tasks.models import Plan, Step, Task
from zgent.tasks.research import ResearchTemplate


def _search_step(count: int) -> Step:
    step = Step(
        id="s1",
        goal="检索候选资料",
        kind="tool",
        tool="web_search",
        args={"query": "测试"},
    )
    step.result = json.dumps(
        [{"title": f"T{index}", "url": f"https://example.com/{index}"} for index in range(count)],
        ensure_ascii=False,
    )
    return step


def test_next_steps_fetches_extra_sources():
    template = ResearchTemplate()
    spec = template.build_spec("测试主题", min_sources=3)
    search = _search_step(6)
    task = Task(id="t1", spec=spec, plan=Plan(steps=[search]))

    steps = template.next_steps(task, search)

    assert len(steps) == 5
    assert steps[0].args["url"] == "https://example.com/0"
    assert len({step.id for step in steps}) == len(steps)


def test_next_steps_respects_step_budget():
    template = ResearchTemplate()
    spec = template.build_spec("测试主题", min_sources=3, max_steps=4)
    search = _search_step(6)
    task = Task(id="t2", spec=spec, plan=Plan(steps=[search]))

    steps = template.next_steps(task, search)

    assert len(steps) == 3
