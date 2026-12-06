from __future__ import annotations

import ast
import operator
import re
from datetime import datetime
from html import unescape
from pathlib import Path

import httpx

from ..workspace import Workspace
from .base import ToolRegistry
from .fs import register_fs_tools
from .project import register_project_tools
from .search import register_search
from .shell import register_shell_tools
from .todo import TodoList, register_todo_tools

_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY_OPS = {ast.UAdd: operator.pos, ast.USub: operator.neg}


def _eval_node(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _eval_node(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        return _BIN_OPS[type(node.op)](_eval_node(node.left), _eval_node(node.right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return _UNARY_OPS[type(node.op)](_eval_node(node.operand))
    raise ValueError("表达式包含不支持的语法")


def _html_to_text(html: str) -> str:
    html = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", html)
    html = re.sub(r"(?s)<!--.*?-->", " ", html)
    html = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</h[1-6]>", "\n", html)
    text = re.sub(r"(?s)<[^>]+>", " ", html)
    text = unescape(text)
    lines = [re.sub(r"[ \t\u00a0]+", " ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def build_tools(
    workspace: Path | None = None,
    todos: TodoList | None = None,
    project_dir: Path | None = None,
    work_in_project: bool = False,
) -> ToolRegistry:
    """通用任务工具集：计算、时间、联网检索、网页抓取、工作区文件、命令执行、任务清单。

    workspace 为 None 时不注册文件与命令工具，CLI 单测与离线场景保持最小工具面。
    project_dir 给出时额外注册三个只读项目工具——项目源码可读，产出物仍写沙箱。

    work_in_project=True 且 project_dir 有效时切换为「在项目里工作」：
    文件与命令工具直接落在项目根（.zgent/ 状态目录写保护），不再注册只读
    项目工具；项目目录无效则退回沙箱模式。
    """

    registry = ToolRegistry()

    @registry.tool("计算数学表达式，例如 (12+3)*4**2")
    def calc(expression: str) -> str:
        value = _eval_node(ast.parse(expression, mode="eval"))
        return f"{expression} = {value:g}"

    @registry.tool("获取当前本地日期与时间")
    def now() -> str:
        return datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z (%A)")

    @registry.tool("抓取网页并返回去掉标签后的正文，用于探索和查资料")
    async def fetch(url: str, max_chars: int = 6000) -> str:
        if not url.startswith(("http://", "https://")):
            return "错误：url 必须以 http:// 或 https:// 开头"
        async with httpx.AsyncClient(follow_redirects=True, timeout=20.0) as client:
            response = await client.get(url, headers={"User-Agent": f"Zgent/{__version__}"})
            response.raise_for_status()
        return _html_to_text(response.text)[:max_chars]

    register_search(registry)
    register_todo_tools(registry, todos or TodoList())

    if work_in_project and project_dir is not None:
        project_root = Path(project_dir).resolve()
        if project_root.is_dir():
            register_fs_tools(
                registry, Workspace(project_root, write_blocklist=(".zgent",))
            )
            register_shell_tools(registry, project_root)
            return registry

    if project_dir is not None:
        register_project_tools(registry, Path(project_dir))

    if workspace is not None:
        root = Path(workspace)
        root.mkdir(parents=True, exist_ok=True)
        register_fs_tools(registry, Workspace(root))
        register_shell_tools(registry, root)

    return registry
