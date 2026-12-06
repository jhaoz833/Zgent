from __future__ import annotations

import json
from typing import Any

from ..intent.state import IntentState
from ..workspace import Workspace
from .models import Task, TaskSpec

CODE_SYSTEM = """[ZGENT:CODE_INVESTIGATOR]
你是 Zgent 的代码调查员。当前是只读阶段：只能读取仓库，绝不能修改任何文件。

目标：定位问题、理解相关代码，然后提交一份可审查的修改计划。

可用工具：
- list_dir(path, limit)：查看目录
- read_file(path, start, limit)：读取文件（带行号）
- search_code(query, glob, limit)：按正则搜索代码
- submit_plan(...)：提交最终计划

调查规则：
- 先看目录，再搜索关键符号，再读关键文件。总工具调用不超过 {max_reads} 次。
- 不要猜测文件内容，必须真实读取。
- 修改计划中的每个文件路径都必须真实存在，并且必须先用 read_file 读过，不能凭猜测。
- 不确定的地方写进 open_questions，不要假装知道。
- {submit_instruction}"""

SUBMIT_TOOL_INSTRUCTION = "准备好后调用 submit_plan 提交计划，不要只在正文里描述。"
SUBMIT_TEXT_INSTRUCTION = (
    "准备好后直接输出一个 JSON 对象，不要调用 submit_plan，也不要加代码块围栏。"
    '结构：{"summary": "...", "findings": [{"file": "相对路径", "issue": "...", "evidence": "..."}], '
    '"changes": [{"file": "相对路径", "description": "改什么", "verification": "怎么验证"}], '
    '"risks": ["..."], "open_questions": ["..."]}。'
    "路径字段名必须是 file。"
)

SECTIONS = ["## 仓库理解", "## 定位", "## 修改方案", "## 验证", "## 风险与未决"]
PLACEHOLDERS = ["TODO", "待补充", "（略）", "(略)"]

CODE_EXECUTOR = """[ZGENT:CODE_EXECUTOR]
你现在处于执行阶段。仓库是一份可写的工作快照，你只能修改已批准计划中列出的文件。

输出要求：只用 SEARCH/REPLACE 块表示改动，不要输出 JSON，不要解释。
每个块前面单独一行写文件相对路径，再从下面四种标记开始：
<<<<<<< SEARCH
要替换的原文（逐字符复制，保留缩进与空行）
=======
替换后的文本
>>>>>>> REPLACE

编辑规则：
- 第一行必须是下方“允许修改的文件”列表里的真实路径，不要照抄示例，也不要写“相对路径：”之类的前缀。
- SEARCH 必须与当前文件内容逐字符一致（保留缩进、空行、标点），并且在文件中只出现一次。
- 不要输出整份文件；不要修改计划之外的文件；不要动测试文件。
- 新增代码时，SEARCH 取附近一段稳定的原文作为锚点，REPLACE 中包含该锚点与新增内容。
- 保持最小改动，不要顺手重构无关代码。
- 如果上一轮测试失败，先分析失败原因再给出修正后的完整 SEARCH/REPLACE 块（不是增量补丁）。
- 可以输出多个块；每个块前都要写一遍真实路径。"""


def normalize_rel(path: str) -> str:
    value = str(path or "").strip().replace("\\", "/")
    while value.startswith("./"):
        value = value[2:]
    return value


def item_file(item: dict[str, Any]) -> str:
    """取出条目里的相对路径：模型常把 file 写成 path，这里统一。"""
    return normalize_rel(item.get("file") or item.get("path") or "")


def build_code_input(
    task: Task,
    repo_map: str,
    test_command: str,
    intent_block: str = "",
) -> str:
    intent_part = f"{intent_block}\n\n" if intent_block else ""
    return (
        f"任务目标：{task.spec.goal}\n"
        f"测试命令：{test_command or '未指定'}\n\n"
        f"{intent_part}"
        f"仓库快照：\n{repo_map}\n\n"
        "请先调查，然后按系统要求提交修改计划。"
    )


def build_executor_input(
    task: Task,
    files: dict[str, str],
    test_command: str,
    attempt: int,
    last_result: str,
) -> str:
    changes = [item_file(item) for item in (task.proposal or {}).get("changes") or []]
    parts = [
        f"任务目标：{task.spec.goal}",
        f"验证命令：{test_command or '未指定'}",
        f"执行尝试：第 {attempt} 次",
        "",
        "已批准计划中的修改项：",
        *[
            f"- {item_file(item)}：{item.get('description', '')}"
            for item in (task.proposal or {}).get("changes") or []
            if isinstance(item, dict)
        ],
        "",
        f"当前文件内容（共 {len(files)} 个）：",
    ]
    for path, text in files.items():
        parts.append(f"\n----- {path} -----\n{text}\n----- {path} 结束 -----")
    if last_result:
        parts += ["", "上一轮测试输出（末尾部分）：", last_result]
        parts += ["", "请输出修正后的 SEARCH/REPLACE 块。"]
    else:
        parts += ["", "请输出 SEARCH/REPLACE 块，修改上述计划文件。"]

    planned = "\n".join(f"- {item}" for item in changes if item) or "- （无）"
    parts.append(f"\n允许修改的文件（第一行必须原样从这里选一个）：\n{planned}")
    return "\n".join(parts)


class CodeTemplate:
    """代码任务模板：只读规划（调查 → 计划），可选执行阶段（补丁 → 验证）。"""

    name = "code"
    artifact_name = "plan.md"

    def __init__(self, workspace: Workspace) -> None:
        self.workspace = workspace

    @staticmethod
    def build_spec(
        goal: str,
        test_command: str = "",
        max_reads: int = 10,
        max_seconds: float = 300.0,
        min_files: int = 2,
        write_files: bool = False,
        session_id: str = "",
        extra_constraints: list[str] | None = None,
        max_repairs: int = 1,
    ) -> TaskSpec:
        constraints = [
            "只读阶段：禁止修改仓库",
            "只允许 list_dir / read_file / search_code",
            f"验证命令：{test_command or '未指定'}",
        ]
        if extra_constraints:
            constraints.extend(extra_constraints)
        acceptance = [
            "计划包含 仓库理解 / 定位 / 修改方案 / 验证 / 风险 五部分",
            "修改方案至少包含一项",
            "计划中涉及的文件必须存在",
            f"至少真实读取 {min_files} 个文件",
        ]
        if write_files:
            constraints.insert(0, "执行阶段：只能修改计划内文件，必须跑通验证命令")
            acceptance += [
                "补丁成功应用且生成 diff",
                "验证命令通过",
                "改动文件不超出计划范围",
            ]
        else:
            acceptance.append("快照指纹前后一致")
        return TaskSpec(
            goal=goal,
            constraints=constraints,
            allowed_tools=["list_dir", "read_file", "search_code"],
            output_format="markdown",
            acceptance=acceptance,
            max_steps=max_reads,
            max_seconds=max_seconds,
            max_repairs=max_repairs,
            min_files=min_files,
            write_files=write_files,
            session_id=session_id,
        )

    def check(self, task: Task, report: str) -> list[dict[str, Any]]:
        proposal = task.proposal or {}
        changes = proposal.get("changes") or []
        missing: list[str] = []
        for change in changes:
            if not isinstance(change, dict):
                continue
            file = item_file(change)
            if not file:
                missing.append("(空路径)")
                continue
            try:
                target = self.workspace._safe(file)
            except PermissionError:
                missing.append(file)
                continue
            if not target.is_file():
                missing.append(file)

        read_files = {
            str(record.get("args", {}).get("path", ""))
            for record in task.investigation
            if record.get("tool") == "read_file" and record.get("ok")
        }
        read_files.discard("")
        placeholders = [item for item in PLACEHOLDERS if item in report]

        checks: list[dict[str, Any]] = [
            {
                "name": "plan_length",
                "passed": len(report) >= 300,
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
                "name": "has_changes",
                "passed": len(changes) >= 1,
                "detail": f"{len(changes)} 项修改",
            }
        )
        checks.append(
            {
                "name": "files_exist",
                "passed": not missing,
                "detail": "全部存在" if not missing else f"不存在：{', '.join(missing[:4])}",
            }
        )
        checks.append(
            {
                "name": "investigated",
                "passed": len(read_files) >= max(1, task.spec.min_files),
                "detail": f"读取 {len(read_files)} 个文件（要求 {task.spec.min_files}）",
            }
        )
        if task.spec.write_files:
            execution = task.execution or {}
            changed = execution.get("changed_files") or []
            guarded = execution.get("write_guard_ok") is True
            checks += [
                {
                    "name": "patch_applied",
                    "passed": execution.get("diff_ok") is True,
                    "detail": (
                        f"改动 {len(changed)} 个文件：{', '.join(changed[:4])}"
                        if changed
                        else "未产生任何改动"
                    ),
                },
                {
                    "name": "write_guard",
                    "passed": guarded,
                    "detail": "改动均在计划范围内" if guarded else (execution.get("write_guard_detail") or "未校验"),
                },
                {
                    "name": "tests_passed",
                    "passed": execution.get("test_ok") is True,
                    "detail": execution.get("test_detail") or "未运行验证命令",
                },
            ]
        else:
            checks.append(
                {
                    "name": "readonly_untouched",
                    "passed": task.repo.get("readonly_ok") is True,
                    "detail": "快照指纹一致" if task.repo.get("readonly_ok") else "快照发生变化或未校验",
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

    def render_plan(self, task: Task) -> str:
        proposal = task.proposal or {}
        repo = task.repo or {}
        lines: list[str] = [f"# 修改计划：{task.spec.goal}", ""]

        lines += ["## 仓库理解", proposal.get("summary") or "（未提供）", ""]
        if repo:
            lines += [
                f"- 源仓库：`{repo.get('source', '')}`",
                f"- 快照目录：`{repo.get('snapshot', '')}`",
                f"- 基线：`{repo.get('baseline', '')}`",
                f"- 文件数：{repo.get('files', 0)}",
                "",
            ]

        state = (task.intent or {}).get("state")
        if state:
            try:
                lines += ["## 意图分析", IntentState.from_dict(state).as_prompt_block(), ""]
            except (ValueError, TypeError):
                pass

        lines.append("## 定位")
        findings = proposal.get("findings") or []
        if findings:
            for finding in findings:
                if not isinstance(finding, dict):
                    continue
                file = item_file(finding)
                issue = finding.get("issue", "")
                evidence = finding.get("evidence", "")
                suffix = f"（依据：{evidence}）" if evidence else ""
                lines.append(f"- `{file}` — {issue}{suffix}")
        else:
            lines.append("- 未提供具体定位")
        lines.append("")

        lines.append("## 修改方案")
        changes = proposal.get("changes") or []
        for index, change in enumerate(changes, 1):
            if not isinstance(change, dict):
                continue
            file = item_file(change)
            lines.append(f"{index}. `{file}` — {change.get('description', '')}")
            if change.get("verification"):
                lines.append(f"   - 验证：{change['verification']}")
        if not changes:
            lines.append("- 未提供修改方案")
        lines.append("")

        lines.append("## 验证")
        verifications = []
        for change in changes:
            if isinstance(change, dict) and change.get("verification"):
                if change["verification"] not in verifications:
                    verifications.append(change["verification"])
        if verifications:
            lines.extend(f"- {item}" for item in verifications)
        else:
            lines.append("- 尚未指定验证命令")
        lines.append("")

        lines.append("## 风险与未决")
        risks = proposal.get("risks") or []
        questions = proposal.get("open_questions") or []
        if risks:
            lines.extend(f"- 风险：{item}" for item in risks)
        if questions:
            lines.extend(f"- 未决：{item}" for item in questions)
        if not risks and not questions:
            lines.append("- 无")
        lines.append("")

        lines.append("## 执行结果")
        execution = task.execution or {}
        if task.spec.write_files and execution:
            status_mark = "通过" if execution.get("test_ok") else "未通过"
            lines.append(f"- 沙箱后端：`{execution.get('sandbox', '未运行')}`")
            lines.append(f"- 验证命令：`{execution.get('test_command') or '未指定'}` → {status_mark}")
            lines.append(f"- 尝试次数：{execution.get('attempts', 0)}")
            changed = execution.get("changed_files") or []
            lines.append(f"- 改动文件：{'、'.join(f'`{item}`' for item in changed) or '无'}")
            if execution.get("diff_artifact"):
                lines.append(f"- 完整 diff：`{execution['diff_artifact']}`")
            if execution.get("write_guard_detail"):
                lines.append(f"- 写入校验：{execution['write_guard_detail']}")
            test_output = (execution.get("test_output") or "").strip()
            if test_output:
                tail = "\n".join(test_output.splitlines()[-20:])
                lines += ["", "```text", tail, "```"]
        else:
            lines.append("- 未启用执行阶段（只读规划）")
        lines.append("")

        lines.append("## 调查记录")
        if task.investigation:
            for record in task.investigation:
                args = json.dumps(record.get("args", {}), ensure_ascii=False)
                mark = "成功" if record.get("ok") else "失败"
                lines.append(f"- `{record.get('tool')}` {args} → {mark}")
        else:
            lines.append("- 无")
        lines.append("")
        return "\n".join(lines)
