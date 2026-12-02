from __future__ import annotations

from .models import Step, Task

PLANNER_SYSTEM = """[ZGENT:PLANNER]
你是 Zgent 的任务规划器。把任务目标拆成可执行、可验收的步骤。

只输出一个 JSON 对象，不要代码块围栏，不要任何解释。

结构：
{{
  "rationale": "一句话说明思路",
  "steps": [
    {{
      "id": "s1",
      "goal": "这一步要达成什么",
      "kind": "tool",
      "tool": "web_search",
      "args": {{"query": "..."}},
      "depends_on": [],
      "expected": "预期产物"
    }}
  ]
}}

规则：
- 步骤数 3 到 {max_steps}。
- kind 只能是 "tool" 或 "think"；think 表示只做推理，不调用工具。
- tool 必须来自：{tools}。
- 研究类任务必须包含至少一个 web_search 步骤。
- 不要自己编造网页 URL，也不要规划 fetch 步骤；系统会根据搜索结果自动补全抓取步骤。
- depends_on 只能引用前面已经出现的 step id。
- 不要规划"写报告"这一步，系统会自动完成写作与验收。
"""

WORKER_SYSTEM = """[ZGENT:WORKER]
你在执行研究任务中的一个推理步骤。只基于给定的已知材料作答，不要编造事实或链接。
输出简洁的要点，不超过 200 字。"""

WRITER_SYSTEM = """[ZGENT:WRITER]
你是报告撰写者。只能使用给定材料里的事实与链接，不得编造。

必须满足：
- 输出 Markdown。
- 依次包含这三个二级标题：## 结论、## 关键发现、## 来源。
- 每个事实性判断都要能在材料中找到依据。
- 来源区逐行列出材料中给出的来源，格式：- [标题](URL)。
- 不得引用材料之外的 URL。
- 不要出现 TODO、待补充、（略）这类占位内容。"""

REPAIR_SYSTEM = """[ZGENT:REPAIR]
你是报告修订者。根据验收失败原因修订报告，只依据给定来源，不得新增材料之外的链接。
仍然必须包含：## 结论、## 关键发现、## 来源。
只输出修订后的完整 Markdown 报告。"""


def build_planner_input(task: Task) -> str:
    spec = task.spec
    constraints = "\n".join(f"- {item}" for item in spec.constraints) or "- 无"
    acceptance = "\n".join(f"- {item}" for item in spec.acceptance) or "- 无"
    return (
        f"任务目标：{spec.goal}\n\n"
        f"约束：\n{constraints}\n\n"
        f"验收标准：\n{acceptance}\n\n"
        f"至少需要 {spec.min_sources} 个真实来源。\n"
        "请输出计划 JSON。"
    )


def build_worker_input(task: Task, step: Step) -> str:
    history = []
    for done in task.plan.steps if task.plan else []:
        if done.status == "succeeded" and done.result:
            history.append(f"### {done.id} {done.goal}\n{done.result[:1500]}")
    material = "\n\n".join(history) or "（暂无材料）"
    return f"当前步骤：{step.goal}\n预期产物：{step.expected}\n\n已知材料：\n{material}"


def build_writer_input(task: Task) -> str:
    sources = "\n".join(f"- [{item['title']}]({item['url']})" for item in task.sources) or "（无）"
    results = []
    for step in task.plan.steps if task.plan else []:
        if step.result:
            results.append(f"### {step.id} {step.goal}\n{step.result[:2500]}")
    material = "\n\n".join(results) or "（无）"
    return (
        f"任务目标：{task.spec.goal}\n\n"
        f"可用来源（只能引用这些）：\n{sources}\n\n"
        f"步骤材料：\n{material}\n\n"
        "请写出最终报告。"
    )


def build_repair_input(task: Task, report: str, failed: list[dict]) -> str:
    sources = "\n".join(f"- [{item['title']}]({item['url']})" for item in task.sources) or "（无）"
    problems = "\n".join(f"- {item['name']}: {item['detail']}" for item in failed) or "- 未通过"
    return (
        f"任务目标：{task.spec.goal}\n\n"
        f"可用来源（只能引用这些）：\n{sources}\n\n"
        f"当前报告：\n{report[:6000]}\n\n"
        f"验收失败原因：\n{problems}\n\n"
        "请输出修订后的完整报告。"
    )
