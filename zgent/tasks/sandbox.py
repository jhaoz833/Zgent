from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

MAX_CAPTURE = 12000


@dataclass
class ExecResult:
    ok: bool
    code: int
    output: str
    backend: str
    duration: float
    timed_out: bool = False
    detail: str = ""

    def tail(self, limit: int = 3000) -> str:
        text = self.output or self.detail
        return text[-limit:]


def _clean_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """只保留运行测试必需的环境变量，避免把宿主的 PYTHONPATH 等注入被测仓库。"""
    keep = (
        "PATH",
        "PATHEXT",
        "SYSTEMROOT",
        "SYSTEMDRIVE",
        "WINDIR",
        "COMSPEC",
        "TEMP",
        "TMP",
        "HOME",
        "USERPROFILE",
        "LANG",
        "LC_ALL",
    )
    env = {key: os.environ[key] for key in keep if key in os.environ}
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    if extra:
        env.update(extra)
    return env


def _truncate(text: str, limit: int = MAX_CAPTURE) -> str:
    if len(text) <= limit:
        return text
    head = limit // 3
    tail = limit - head
    return text[:head] + "\n...[中间输出已截断]...\n" + text[-tail:]


class Sandbox:
    """执行后端：只允许在被测仓库根目录内运行命令，并受墙钟超时约束。"""

    name = "base"

    def available(self) -> bool:
        return True

    def describe(self) -> str:
        return self.name

    async def run(self, command: str, root: Path, timeout: float) -> ExecResult:
        raise NotImplementedError


def _spawn(argv: list[str] | str, cwd: Path, timeout: float, shell: bool) -> ExecResult:
    started = time.time()
    try:
        process = subprocess.Popen(
            argv,
            cwd=str(cwd),
            shell=shell,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=_clean_env(),
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) if os.name == "nt" else 0,
        )
    except OSError as exc:
        return ExecResult(False, -1, "", "local", 0.0, detail=f"无法启动命令：{exc}")

    try:
        output, _ = process.communicate(timeout=timeout)
        return ExecResult(
            ok=process.returncode == 0,
            code=process.returncode or 0,
            output=_truncate(output or ""),
            backend="local",
            duration=round(time.time() - started, 2),
        )
    except subprocess.TimeoutExpired:
        _kill(process)
        try:
            output, _ = process.communicate(timeout=5)
        except Exception:
            output = ""
        return ExecResult(
            ok=False,
            code=-1,
            output=_truncate(output or ""),
            backend="local",
            duration=round(time.time() - started, 2),
            timed_out=True,
            detail=f"测试命令超过 {timeout:.0f}s 未结束，已强制终止",
        )


def _kill(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(process.pid)],
                capture_output=True,
                timeout=10,
            )
        else:
            process.kill()
    except Exception:
        try:
            process.kill()
        except Exception:
            pass


class LocalSandbox(Sandbox):
    """本地子进程：不隔离文件系统与网络，只做 cwd 约束、环境清理与超时。

    适合本机离线验证；真正的隔离请切到 docker 后端。
    """

    name = "local"

    def describe(self) -> str:
        return "local（本地子进程，无文件系统/网络隔离）"

    async def run(self, command: str, root: Path, timeout: float) -> ExecResult:
        return await asyncio.to_thread(_spawn, command, root, timeout, True)


def _wsl_path(path: Path) -> str:
    resolved = path.resolve()
    posix = resolved.as_posix()
    if len(posix) > 1 and posix[1] == ":":
        return f"/mnt/{posix[0].lower()}{posix[2:]}"
    return posix


class WslSandbox(Sandbox):
    """WSL 后端：在 Linux 发行版内运行，路径自动映射到 /mnt/<盘符>。"""

    name = "wsl"

    def __init__(self, distro: str = "Ubuntu-22.04") -> None:
        self.distro = distro

    def available(self) -> bool:
        if shutil.which("wsl") is None:
            return False
        try:
            listed = subprocess.run(
                ["wsl", "-l", "-q"], capture_output=True, text=True, timeout=20
            )
        except Exception:
            return False
        return listed.returncode == 0 and self.distro in listed.stdout.replace("\x00", "")

    def describe(self) -> str:
        return f"wsl:{self.distro}"

    async def run(self, command: str, root: Path, timeout: float) -> ExecResult:
        inner = f"cd {_shell_quote(_wsl_path(root))} && {command}"
        argv = ["wsl", "-d", self.distro, "-e", "bash", "-lc", inner]
        result = await asyncio.to_thread(_spawn, argv, root, timeout, False)
        result.backend = self.describe()
        return result


class DockerSandbox(Sandbox):
    """Docker 后端：仓库只以 /work 挂载、禁用网络，镜像内需自带测试依赖。"""

    name = "docker"

    def __init__(self, image: str = "python:3.11-slim", network: str = "none") -> None:
        self.image = image
        self.network = network

    def available(self) -> bool:
        if shutil.which("docker") is None:
            return False
        try:
            probe = subprocess.run(["docker", "info"], capture_output=True, timeout=20)
        except Exception:
            return False
        return probe.returncode == 0

    def describe(self) -> str:
        return f"docker:{self.image}"

    async def run(self, command: str, root: Path, timeout: float) -> ExecResult:
        argv = [
            "docker",
            "run",
            "--rm",
            f"--network={self.network}",
            "--cpus=2",
            "--memory=1g",
            "--pids-limit=256",
            "-v",
            f"{root.resolve()}:/work",
            "-w",
            "/work",
            self.image,
            "bash",
            "-lc",
            command,
        ]
        result = await asyncio.to_thread(_spawn, argv, root, timeout, False)
        result.backend = self.describe()
        return result


def _shell_quote(value: str) -> str:
    return "'" + value.replace("'", "'\\''") + "'"


class SandboxUnavailable(RuntimeError):
    pass


def resolve_sandbox(kind: str = "auto", image: str = "", distro: str = "") -> Sandbox:
    """选择执行后端；auto 优先 docker，其次是本地子进程。"""
    docker = DockerSandbox(image=image or "python:3.11-slim")
    if kind == "docker":
        if not docker.available():
            raise SandboxUnavailable(
                "未检测到可用的 Docker（未安装或守护进程未启动）。"
                "请安装 Docker Desktop，或用 --sandbox local 显式使用本地子进程。"
            )
        return docker
    if kind == "wsl":
        wsl = WslSandbox(distro=distro or "Ubuntu-22.04")
        if not wsl.available():
            raise SandboxUnavailable(f"未找到可用的 WSL 发行版：{wsl.distro}")
        return wsl
    if kind == "local":
        return LocalSandbox()
    return docker if docker.available() else LocalSandbox()
