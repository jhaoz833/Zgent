"""项目只读工具：让 Agent 能看项目源码，但写不进项目目录。

沙箱（``<项目>/.zgent/workspace/``）负责产出物，项目源码目录只读。
分开是刻意的：Agent 可以把项目当参考资料随便读，但所有改动都落在沙箱里，
不会污染用户的代码仓库。
"""

from __future__ import annotations

from pathlib import Path

from ..workspace import Workspace
from .base import ToolRegistry


def register_project_tools(registry: ToolRegistry, project_dir: Path) -> None:
    """注册三个只读项目工具。

    项目目录不存在时不注册——模型看不到不存在的工具。
    """
    root = Path(project_dir).expanduser()
    if not root.is_dir():
        return
    workspace = Workspace(root)

    @registry.tool(
        "列出项目目录下的内容（path 为相对项目根的目录，默认当前目录）。"
        "项目是只读的，产出物请写到工作区。"
    )
    def list_project(path: str = ".") -> str:
        return workspace.list_dir(path)

    @registry.tool(
        "读取项目里的文件内容，带行号（start 为起始行，limit 为最多读取的行数）。"
        "项目是只读的，产出物请写到工作区。"
    )
    def read_project_file(path: str, start: int = 1, limit: int = 200) -> str:
        return workspace.read_file(path, start=start, limit=limit)

    @registry.tool(
        "在项目里按规则或关键字搜索代码/文本（glob 限定文件名，例如 *.py 或 *.md）。"
        "项目是只读的，产出物请写到工作区。"
    )
    def search_project(query: str, glob: str = "*", limit: int = 40) -> str:
        return workspace.search_code(query, glob=glob, limit=limit)
