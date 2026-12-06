"""受限命令执行：只在工作区内运行，带超时、进程树清理与危险命令拦截。"""

from __future__ import annotations

import asyncio
import os
import re
import sys
from pathlib import Path

from .base import ToolRegistry

MAX_TIMEOUT = 300.0
_DENY = re.compile(
    r"(?i)(\brm\s+-[a-z]*r[a-z]*f?\s+/(?:\s|$)"      # rm -rf /
    r"|\bformat\s+[a-z]:"
    r"|\bdel\s+/[a-z]*\s+[a-z]:\\"
    r"|\bshutdown\b|\breboot\b|\bhalt\b"
    r"|\bmkfs\b|\bdiskpart\b"
    r"|>\s*/dev/sd[a-z]"
    r"|:\(\)\s*\{.*\};\s*:)"
)


def _kill_tree(process: asyncio.subprocess.Process) -> None:
    if process.returncode is not None:
        return
    if sys.platform == "win32":
        try:
            os.system(f"taskkill /T /F /PID {process.pid} >nul 2>&1")
        except OSError:
            pass
    try:
        process.kill()
    except ProcessLookupError:
        pass


def register_shell_tools(registry: ToolRegistry, root: Path) -> None:
    root = root.resolve()

    @registry.tool(
        "在工作区目录里执行一条命令（shell 语法），返回退出码与输出。"
        "用于跑测试、构建、数据处理等；每次调用都需要用户批准。"
        "长任务请把 timeout 调大，最长 300 秒。"
    )
    async def run_command(command: str, timeout: int = 60) -> str:
        command = command.strip()
        if not command:
            return "错误：command 不能为空"
        if _DENY.search(command):
            return "错误：命令被安全策略拦截（疑似破坏性操作）"
        seconds = max(1.0, min(MAX_TIMEOUT, float(timeout)))

        process = await asyncio.create_subprocess_shell(
            command,
            cwd=str(root),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        try:
            stdout, _ = await asyncio.wait_for(process.communicate(), timeout=seconds)
        except asyncio.TimeoutError:
            _kill_tree(process)
            await asyncio.sleep(0)
            return f"错误：命令超过 {seconds:.0f}s 未结束，已终止。\n命令：{command}"
        except asyncio.CancelledError:
            _kill_tree(process)
            raise

        text = (stdout or b"").decode("utf-8", errors="replace").strip()
        code = process.returncode if process.returncode is not None else -1
        head = f"退出码 {code}"
        return f"{head}\n{text}" if text else f"{head}（无输出）"
