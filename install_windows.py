"""给 Zgent 桌面版创建 / 移除桌面与开始菜单快捷方式。

```bash
python install_windows.py                      # 装快捷方式（默认找 dist/Zgent/Zgent.exe）
python install_windows.py --target D:\\apps\\Zgent.exe
python install_windows.py --uninstall          # 移除
```

真正干活的是同目录下的 install-shortcut.ps1（走 WScript.Shell COM，
生成的 .lnk 带图标和工作目录）。本脚本只是把它包一层，方便命令行调用，
顺便把「exe 不存在」这类错误讲清楚。
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SCRIPT = ROOT / "install-shortcut.ps1"
DEFAULT_EXE = ROOT / "dist" / "Zgent" / "Zgent.exe"
APP_NAME = "Zgent"


def _powershell() -> str:
    for name in ("powershell", "pwsh"):
        found = shutil.which(name)
        if found:
            return found
    raise RuntimeError("找不到 PowerShell，无法创建快捷方式")


def run(target: Path | None, uninstall: bool, desktop_dir: str = "", programs_dir: str = "") -> int:
    if not SCRIPT.is_file():
        print(f"缺少脚本：{SCRIPT}", file=sys.stderr)
        return 2

    command = [
        _powershell(),
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(SCRIPT),
    ]
    if uninstall:
        command += ["-Mode", "Uninstall"]
    else:
        if target is None:
            target = DEFAULT_EXE
        if not target.is_file():
            print(
                f"找不到桌面版程序：{target}\n"
                f"先构建一次（python build_windows.py），或用 --target 指定 exe。",
                file=sys.stderr,
            )
            return 2
        command += ["-Target", str(target)]
    if desktop_dir:
        command += ["-DesktopDir", desktop_dir]
    if programs_dir:
        command += ["-ProgramsDir", programs_dir]

    completed = subprocess.run(
        command,
        capture_output=True,
        # PowerShell 输出已强制为 UTF-8；replace 兜底，避免个别系统上
        # 一个坏字节把整个调用炸掉。
        encoding="utf-8",
        errors="replace",
    )
    output = (completed.stdout or "").strip()
    error = (completed.stderr or "").strip()
    if output:
        for line in output.splitlines():
            print(f"  {line}")
    if completed.returncode != 0:
        if error:
            print(error, file=sys.stderr)
        print(f"快捷方式操作失败（退出码 {completed.returncode}）", file=sys.stderr)
        return completed.returncode
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="安装 / 移除 Zgent 桌面快捷方式")
    parser.add_argument("--target", help=f"桌面版 exe 路径，默认 {DEFAULT_EXE}")
    parser.add_argument("--uninstall", action="store_true", help="移除快捷方式")
    parser.add_argument("--desktop-dir", help="覆盖桌面目录（测试用）")
    parser.add_argument("--programs-dir", help="覆盖开始菜单目录（测试用）")
    args = parser.parse_args()

    target = Path(args.target).expanduser().resolve() if args.target else None
    try:
        return run(target, args.uninstall, args.desktop_dir, args.programs_dir)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
