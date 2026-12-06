"""工作区文件工具：全部经过 Workspace 路径守卫，越界、符号链接、超大文件一律拒绝。"""

from __future__ import annotations

from ..workspace import Workspace
from .base import ToolRegistry


def register_fs_tools(registry: ToolRegistry, workspace: Workspace) -> None:
    root = workspace.root

    @registry.tool("列出工作区目录内容。path 为相对工作区的目录，默认当前目录")
    def list_files(path: str = ".") -> str:
        return workspace.list_dir(path)

    @registry.tool("读取工作区文件内容，带行号。start 为起始行，limit 为最多读取的行数")
    def read_file(path: str, start: int = 1, limit: int = 200) -> str:
        return workspace.read_file(path, start=start, limit=limit)

    @registry.tool(
        "写入工作区文件（整文件覆盖）。只能写工作区内的相对路径；写前建议先 read_file 确认原内容"
    )
    def write_file(path: str, content: str) -> str:
        relative = workspace.write_file(path, content)
        size = (root / relative).stat().st_size
        return f"已写入 {relative}（{size} 字节，{len(content.splitlines())} 行）"

    @registry.tool(
        "在工作区里创建文件夹，path 为相对路径，可多级（如 src/utils）。已存在时不报错"
    )
    def create_directory(path: str) -> str:
        relative = workspace.create_directory(path)
        return f"已创建目录 {relative}"

    @registry.tool(
        "按原文精确替换文件中的一段内容。old 必须与文件逐字符一致且只出现一次；"
        "多处修改请分多次调用。优先用它，而不是整文件覆盖"
    )
    def edit_file(path: str, old: str, new: str) -> str:
        relative, diff = workspace.edit_file(path, old, new)
        return f"已修改 {relative}\n{diff}" if diff else f"已修改 {relative}"

    @registry.tool("在工作区里按正则或关键词搜索代码/文本。glob 限定文件名，例如 *.py 或 *.md")
    def search_files(query: str, glob: str = "*", limit: int = 40) -> str:
        return workspace.search_code(query, glob=glob, limit=limit)
