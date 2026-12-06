"""推理档位、权限模式、计划/执行模式——输入区那几个标准件的后端语义。

界面上的一个下拉框，在这里对应一条可执行的规则：

- **推理档位**：不只是给模型传个参数，还决定 harness 侧给多少执行预算
  （步数、修复次数）。这样在不支持 reasoning_effort 的本地服务上同样有效。
- **权限模式**：决定哪些工具要问人、哪些自动放行、哪些直接禁用。
- **计划 / 执行**：计划模式下只读——不写文件、不跑命令。
"""

from __future__ import annotations

# ------------------------------------------------------------------ 推理档位

EFFORT_LEVELS: tuple[str, ...] = ("low", "medium", "high", "xhigh", "max")

EFFORT_LABELS: dict[str, str] = {
    "low": "低",
    "medium": "中",
    "high": "高",
    "xhigh": "极高",
    "max": "最高",
}

# 档位 → harness 执行预算倍率（步数与修复次数同步放大）。
EFFORT_BUDGET: dict[str, float] = {
    "low": 0.5,
    "medium": 1.0,
    "high": 1.5,
    "xhigh": 2.0,
    "max": 3.0,
}

# 档位 → 透传给模型服务的 reasoning_effort（各家通用取值就这三档）。
EFFORT_REASONING: dict[str, str] = {
    "low": "low",
    "medium": "medium",
    "high": "high",
    "xhigh": "high",
    "max": "high",
}

DEFAULT_EFFORT = "medium"


def normalize_effort(value: str | None) -> str:
    """把界面传来的档位收敛到已知取值。"""
    text = str(value or "").strip().lower()
    return text if text in EFFORT_LEVELS else DEFAULT_EFFORT


def effort_budget(effort: str | None) -> float:
    return EFFORT_BUDGET.get(normalize_effort(effort), 1.0)


def effort_reasoning(effort: str | None) -> str:
    return EFFORT_REASONING.get(normalize_effort(effort), "medium")


# ------------------------------------------------------------------ 权限模式

PERMISSION_MODES: tuple[str, ...] = ("ask", "smart", "auto", "readonly")

PERMISSION_LABELS: dict[str, str] = {
    "ask": "每次询问",
    "smart": "智能授权",
    "auto": "全部放行",
    "readonly": "只读模式",
}

PERMISSION_HINTS: dict[str, str] = {
    "ask": "每次要写文件或跑命令都先问你",
    "smart": "只读操作直接放行，写文件与命令仍需确认",
    "auto": "不询问，全部放行（仅限可信环境）",
    "readonly": "禁止写文件与执行命令",
}

DEFAULT_PERMISSION = "smart"


def normalize_permission(value: str | None) -> str:
    text = str(value or "").strip().lower()
    return text if text in PERMISSION_MODES else DEFAULT_PERMISSION


# ------------------------------------------------------------- 计划 / 执行

RUN_MODES: tuple[str, ...] = ("plan", "act")

RUN_MODE_LABELS: dict[str, str] = {
    "plan": "计划",
    "act": "执行",
}

RUN_MODE_HINTS: dict[str, str] = {
    "plan": "只读：调研与出方案，不改文件、不跑命令",
    "act": "执行：可以写文件、跑命令并验收",
}

DEFAULT_RUN_MODE = "act"

# 计划模式下放行的工具：全部只读的那批。
READONLY_TOOLS: tuple[str, ...] = (
    "read_file",
    "list_files",
    "search_files",
    "list_project",
    "read_project_file",
    "search_project",
    "web_search",
    "fetch",
    "calc",
    "now",
    "todo_write",
    "todo_update",
)


def normalize_run_mode(value: str | None) -> str:
    text = str(value or "").strip().lower()
    return text if text in RUN_MODES else DEFAULT_RUN_MODE


def allowed_tools_for_mode(mode: str | None, all_tools: list[str]) -> list[str]:
    """计划模式下把有副作用的工具从白名单里剔掉。"""
    if normalize_run_mode(mode) != "plan":
        return list(all_tools)
    return [name for name in all_tools if name in READONLY_TOOLS]


def plan_prompt(mode: str | None) -> str:
    """计划模式下给模型补一段硬约束。"""
    if normalize_run_mode(mode) != "plan":
        return ""
    return (
        "\n# 当前处于计划模式\n"
        "只允许读取与调研：可以列目录、读文件、搜索代码、联网查资料。\n"
        "不要写文件、不要执行命令——需要动手的部分请写成可执行的方案交给用户确认。"
    )
