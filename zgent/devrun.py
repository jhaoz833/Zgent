"""开发模式启动器：免打包、实时预览（`zgent-dev` / `python -m zgent.devrun`）。

启动一个 `python -m zgent.server --dev` 子进程，并盯着两类源码改动：
- `zgent/web/`：由服务端 DevWatcher 感知，浏览器约 1 秒内自动刷新（不重启，会话不中断）；
- `zgent/**/*.py`、`skills/*/SKILL.md`：杀掉子进程并在同一端口重启，浏览器靠新进程的
  boot 令牌变化自动刷新。这样改前端和改后端都不用重新打包，也不用手动重启。

其余参数（--port / --host / --provider / --workspace / --no-open 等）原样透传给 `zgent-web`。
"""

from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

from .dev import lan_addresses

ROOT = Path(__file__).resolve().parent.parent


def _parse(argv: list[str] | None) -> tuple[argparse.Namespace, list[str]]:
    parser = argparse.ArgumentParser(
        prog="zgent-dev",
        description="Zgent 开发模式：免打包实时预览（前端改动自动刷新，后端改动自动重启）",
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--lan", action="store_true",
                        help="监听 0.0.0.0，同一 Wi-Fi 下的手机/平板可用浏览器访问（需已有本地账户）")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--provider", choices=["openai", "mock"], default=None)
    parser.add_argument("--workspace", default="")
    parser.add_argument("--no-open", action="store_true", help="不自动打开浏览器")
    args, extra = parser.parse_known_args(argv)
    if args.lan:
        args.host = "0.0.0.0"
    return args, extra


def _snapshot() -> dict[str, tuple[int, int]]:
    """需要重启服务的文件指纹：后端 .py 与技能包 SKILL.md（前端由 --dev watcher 处理）。"""
    snap: dict[str, tuple[int, int]] = {}
    py_dir = ROOT / "zgent"
    if py_dir.is_dir():
        for path in sorted(py_dir.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            snap[str(path)] = (stat.st_mtime_ns, stat.st_size)
    skills_dir = ROOT / "skills"
    if skills_dir.is_dir():
        for path in sorted(skills_dir.glob("*/SKILL.md")):
            try:
                stat = path.stat()
            except OSError:
                continue
            snap[str(path)] = (stat.st_mtime_ns, stat.st_size)
    return snap


def _changed_names(before: dict[str, tuple[int, int]], after: dict[str, tuple[int, int]]) -> list[str]:
    names = []
    for key in sorted(set(before) | set(after)):
        if before.get(key) != after.get(key):
            try:
                names.append(Path(key).relative_to(ROOT).as_posix())
            except ValueError:
                names.append(Path(key).name)
    return names


def _build_cmd(args: argparse.Namespace, extra: list[str], open_browser: bool) -> list[str]:
    cmd = [
        sys.executable, "-m", "zgent.server",
        "--dev", "--host", args.host, "--port", str(args.port),
    ]
    if args.workspace:
        cmd += ["--workspace", args.workspace]
    if args.provider:
        cmd += ["--provider", args.provider]
    if args.no_open or not open_browser:
        cmd.append("--no-open")
    cmd += extra
    return cmd


def _spawn(args: argparse.Namespace, extra: list[str], open_browser: bool) -> subprocess.Popen:
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(ROOT) + (os.pathsep + existing if existing else "")
    return subprocess.Popen(_build_cmd(args, extra, open_browser), cwd=str(Path.cwd()), env=env)


def _terminate(proc: subprocess.Popen | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        proc.terminate()
    except OSError:
        pass
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
        except OSError:
            pass
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            pass


def _port_available(host: str, port: int) -> bool:
    # 先看有没有人在监听（Windows 上 SO_REUSEADDR 会允许"绑定成功"的假阳性，所以先探连接）
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.3)
        try:
            probe.connect((host, port))
            return False
        except OSError:
            pass
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            if os.name != "nt":
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((host, port))
            return True
        except OSError:
            return False


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass
    args, extra = _parse(argv)
    if not _port_available(args.host, args.port):
        print(f"[dev] 端口 {args.host}:{args.port} 已被占用；换一个端口重试，例如 --port {args.port + 1}")
        return 1

    print("Zgent 开发模式（免打包实时预览）")
    print(f"  地址  http://{args.host}:{args.port}")
    if args.host not in {"127.0.0.1", "localhost", "::1"}:
        addresses = lan_addresses()
        if addresses:
            print(f"  局域网  http://{addresses[0]}:{args.port}  ← 同一 Wi-Fi 的手机/平板用浏览器打开（需本地账户登录）")
            for ip in addresses[1:]:
                print(f"  其它网卡  http://{ip}:{args.port}（WSL/虚拟网卡，一般不用）")
    print(f"  前端  {ROOT / 'zgent' / 'web'} → 改完保存，浏览器自动刷新")
    print(f"  后端  {ROOT / 'zgent'} 下的 .py 与 skills/*/SKILL.md → 自动重启服务并刷新")
    print("  退出  Ctrl+C")
    print("", flush=True)

    snap = _snapshot()
    child: subprocess.Popen | None = _spawn(args, extra, open_browser=True)
    try:
        while True:
            time.sleep(0.4)
            if child.poll() is not None:
                return int(child.returncode or 0)
            current = _snapshot()
            if current == snap:
                continue
            changed = _changed_names(snap, current)
            snap = current
            shown = "、".join(changed[:4]) + (" 等" if len(changed) > 4 else "")
            print(f"[dev] 后端/技能已更新：{shown} → 重启服务（浏览器会自动刷新）", flush=True)
            _terminate(child)
            print("", flush=True)
            child = _spawn(args, extra, open_browser=False)
    except KeyboardInterrupt:
        print("\n[dev] 收到 Ctrl+C，正在停止服务…", flush=True)
        _terminate(child)
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
