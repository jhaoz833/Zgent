from __future__ import annotations

import json
import re
from typing import Any

from .models import Plan, Step, Task, TaskSpec

_URL = re.compile(r"https?://[^\s<>()\[\]\"'，。；、]+")

SECTIONS = ["## 结论", "## 关键发现", "## 来源"]

PLACEHOLDERS = ["TODO", "待补充", "（略）", "(略)"]


def normalize_url(url: str) -> str:
    return url.strip().rstrip(".,;:!?)]}，。；：！？）】")


def extract_urls(text: str) -> set[str]:
    return {normalize_url(match) for match in _URL.findall(text)}


class ResearchTemplate:
    """研究模板：同一个引擎换模板，就能变成学习、探索或陪玩任务。"""

    name = "research"

    def build_spec(
        self,
        goal: str,
        min_sources: int = 3,
        max_steps: int = 8,
        max_seconds: float = 900.0,
        max_repairs: int = 1,
    ) -> TaskSpec:
        return TaskSpec(
            goal=goal,
            constraints=[
                "只使用允许列表内的工具",
                "不得编造链接与事实",
                f"报告至少引用 {min_sources} 个真实抓取过的来源",
            ],
            allowed_tools=["web_search", "fetch", "calc", "now"],
            output_format="markdown",
            acceptance=[
                "报告包含 结论 / 关键发现 / 来源 三个部分",
                f"至少引用 {min_sources} 个来源",
                "所有引用链接都必须实际抓取过",
                "不得出现占位内容",
            ],
            max_steps=max_steps,
            max_seconds=max_seconds,
            max_repairs=max_repairs,
            min_sources=min_sources,
        )

    def fallback_plan(self, spec: TaskSpec) -> Plan:
        return Plan(
            rationale="规划模型不可用，使用确定性降级计划",
            steps=[
                Step(
                    id="s1",
                    goal="检索候选资料",
                    kind="tool",
                    tool="web_search",
                    args={"query": spec.goal[:100], "limit": max(spec.min_sources, 3)},
                    expected="候选来源列表",
                )
            ],
        )

    def validate_plan(self, plan: Plan, spec: TaskSpec) -> str | None:
        ids = [step.id for step in plan.steps]
        if not ids:
            return "计划为空"
        if len(set(ids)) != len(ids):
            return "step id 重复"
        if len(plan.steps) > spec.max_steps:
            return f"步骤数超过上限 {spec.max_steps}"
        allowed = set(spec.allowed_tools)
        for step in plan.steps:
            if step.kind == "tool" and step.tool not in allowed:
                return f"工具 {step.tool} 不在允许列表"
            for dependency in step.depends_on:
                if dependency not in ids:
                    return f"依赖的步骤 {dependency} 不存在"
        if not any(step.tool == "web_search" for step in plan.steps):
            return "研究任务缺少 web_search 步骤"
        return None

    def next_steps(self, task: Task, step: Step) -> list[Step]:
        """搜索结果出来后，由代码决定抓哪几页，不交给模型编 URL。"""
        if step.tool != "web_search":
            return []
        if any(item.tool == "fetch" for item in task.plan.steps if task.plan):
            return []
        try:
            results = json.loads(step.result)
        except (json.JSONDecodeError, TypeError):
            return []
        if not isinstance(results, list):
            return []
        urls = [item["url"] for item in results if isinstance(item, dict) and item.get("url")]
        existing = {item.id for item in task.plan.steps} if task.plan else set()
        # 多抓两个：个别站点会 403/超时，留出损耗余量，避免来源数刚好不够。
        budget = max(1, task.spec.max_steps - len(task.plan.steps)) if task.plan else 5
        wanted = urls[: min(max(task.spec.min_sources + 2, 5), budget)]
        steps: list[Step] = []
        for index, url in enumerate(wanted, 1):
            step_id = f"f{index}"
            while step_id in existing:
                step_id += "_"
            steps.append(
                Step(
                    id=step_id,
                    goal=f"抓取来源 {index}",
                    kind="tool",
                    tool="fetch",
                    args={"url": url, "max_chars": 4000},
                    depends_on=[step.id],
                    expected="页面正文",
                )
            )
        return steps

    def collect_sources(self, step: Step, output: str) -> list[dict[str, str]]:
        if step.tool != "fetch":
            return []
        url = str(step.args.get("url") or "")
        if not url:
            return []
        title = output.splitlines()[0][:80] if output else url
        return [{"url": normalize_url(url), "title": title}]

    def check(self, task: Task, report: str) -> list[dict[str, Any]]:
        cited = extract_urls(report)
        fetched = {normalize_url(item["url"]) for item in task.sources}
        ungrounded = sorted(cited - fetched)
        placeholders = [item for item in PLACEHOLDERS if item in report]

        checks: list[dict[str, Any]] = [
            {
                "name": "report_length",
                "passed": len(report) >= 500,
                "detail": f"{len(report)} 字符",
            }
        ]
        for section in SECTIONS:
            checks.append(
                {
                    "name": f"section:{section}",
                    "passed": section in report,
                    "detail": "存在" if section in report else "缺失",
                }
            )
        checks.append(
            {
                "name": "min_sources",
                "passed": len(fetched) >= task.spec.min_sources,
                "detail": f"{len(fetched)} 个已抓取来源（要求 {task.spec.min_sources}）",
            }
        )
        checks.append(
            {
                "name": "has_citations",
                "passed": len(cited) >= task.spec.min_sources,
                "detail": f"报告引用 {len(cited)} 个链接",
            }
        )
        checks.append(
            {
                "name": "grounded_citations",
                "passed": not ungrounded,
                "detail": "全部可追溯" if not ungrounded else f"未抓取就引用：{', '.join(ungrounded[:3])}",
            }
        )
        checks.append(
            {
                "name": "no_placeholders",
                "passed": not placeholders,
                "detail": "无占位内容" if not placeholders else f"发现 {', '.join(placeholders)}",
            }
        )
        return checks
