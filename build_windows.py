"""构建 Zgent 桌面版：PyInstaller 打包 -> 跑一次自检 -> 产出可分发 zip。

用法：

```bash
python build_windows.py            # onedir（启动快、便于排查，推荐）
python build_windows.py --onefile  # 单文件 exe
python build_windows.py --skip-test # 跳过自检（不建议）
```

自检这一步很关键：很多"打包成功"的 exe 其实根本没把静态资源带进去，
或者一启动就崩。这里直接跑打包出来的 exe，让它自己起服务、打一遍接口，
把报告写回磁盘再判定成败。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SPEC = ROOT / "Zgent.spec"
DIST = ROOT / "dist"
BUILD = ROOT / "build"


def read_version() -> str:
    source = (ROOT / "zgent" / "__init__.py").read_text(encoding="utf-8")
    for line in source.splitlines():
        if line.strip().startswith("__version__"):
            return line.split("=")[1].strip().strip("\"'")
    return "0.0.0"


def ensure_dependencies() -> None:
    missing = []
    for module, package in (("webview", "pywebview>=5.0"), ("PyInstaller", "pyinstaller>=6.0")):
        try:
            __import__(module)
        except ImportError:
            missing.append(package)
    if not missing:
        return
    print(f"安装构建依赖：{', '.join(missing)}")
    subprocess.run(
        [sys.executable, "-m", "pip", "install", *missing],
        check=True,
    )


def run_build(onefile: bool, clean: bool) -> None:
    env = dict(os.environ)
    env["ZGENT_ONEFILE"] = "1" if onefile else "0"
    command = [sys.executable, "-m", "PyInstaller", "--noconfirm"]
    if clean:
        command.append("--clean")
    command.append(str(SPEC))
    print("运行：", " ".join(command))
    subprocess.run(command, check=True, cwd=str(ROOT), env=env)


def exe_path(onefile: bool) -> Path:
    if onefile:
        return DIST / "Zgent.exe"
    return DIST / "Zgent" / "Zgent.exe"


def run_selftest(onefile: bool, timeout: float = 180.0) -> dict:
    """跑打包出来的 exe，让它自检并写报告。"""
    target = exe_path(onefile)
    if not target.is_file():
        raise FileNotFoundError(f"没有找到可执行文件：{target}")

    workdir = Path(tempfile.mkdtemp(prefix="zgent-selftest-"))
    report = workdir / "report.json"
    started = time.monotonic()
    try:
        completed = subprocess.run(
            [str(target), "--selftest", "--data-dir", str(workdir / "home"), "--report", str(report)],
            capture_output=True,
            timeout=timeout,
        )
        code = completed.returncode
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"自检超时（{timeout:.0f}s）", "report": str(report)}
    finally:
        pass

    elapsed = time.monotonic() - started
    payload: dict = {"ok": False, "exit_code": code, "elapsed": round(elapsed, 2), "report": str(report)}
    if report.is_file():
        try:
            payload["report"] = json.loads(report.read_text(encoding="utf-8"))
            payload["ok"] = bool(payload["report"].get("ok"))
        except (OSError, json.JSONDecodeError) as exc:
            payload["error"] = f"报告读取失败：{exc}"
    else:
        payload["error"] = "自检没有产出报告文件"
        stderr = completed.stderr.decode("utf-8", "replace") if completed.stderr else ""
        if stderr:
            payload["stderr"] = stderr[-800:]
    return payload


def clean_stale_archives() -> list[str]:
    """清掉 dist/ 里上一版留下的分发包，避免一堆版本号堆在磁盘上。"""
    removed: list[str] = []
    if not DIST.is_dir():
        return removed
    for path in sorted(DIST.glob("Zgent*.zip")):
        try:
            path.unlink()
            removed.append(path.name)
        except OSError:
            continue
    return removed


def make_zip(onefile: bool, version: str) -> Path:
    """把产物打成可分发的 zip。"""
    DIST.mkdir(parents=True, exist_ok=True)
    mode = "onefile" if onefile else "x64"
    target = DIST / f"Zgent-{version}-win-{mode}.zip"
    if target.exists():
        target.unlink()

    sources: list[tuple[Path, str]]
    if onefile:
        sources = [(DIST / "Zgent.exe", "Zgent/Zgent.exe")]
    else:
        sources = [(DIST / "Zgent", "Zgent")]

    # 下载的人解压后能自己装快捷方式，不用回头找源码。
    helpers = [
        (ROOT / "install-shortcut.ps1", "Zgent/install-shortcut.ps1"),
        (ROOT / "install-shortcut.bat", "Zgent/install-shortcut.bat"),
        (ROOT / "remove-shortcut.bat", "Zgent/remove-shortcut.bat"),
        (ROOT / "使用说明.txt", "Zgent/使用说明.txt"),
    ]

    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path, arcname in sources:
            if path.is_dir():
                for file in sorted(path.rglob("*")):
                    if file.is_file():
                        relative = file.relative_to(path)
                        archive.write(file, str(Path(arcname) / relative))
            elif path.is_file():
                archive.write(path, arcname)
        for path, arcname in helpers:
            if path.is_file():
                archive.write(path, arcname)
    return target


def main() -> int:
    parser = argparse.ArgumentParser(description="构建 Zgent Windows 桌面版")
    parser.add_argument("--onefile", action="store_true", help="打包成单个 exe")
    parser.add_argument("--skip-test", action="store_true", help="跳过打包后的自检")
    parser.add_argument("--no-zip", action="store_true", help="不产出分发 zip")
    parser.add_argument("--install", action="store_true", help="构建后创建桌面与开始菜单快捷方式")
    parser.add_argument("--clean", action="store_true", help="构建前清空 PyInstaller 缓存")
    args = parser.parse_args()

    version = read_version()
    print(f"\nZgent {version} · 构建桌面版（{'onefile' if args.onefile else 'onedir'}）\n")

    ensure_dependencies()
    run_build(args.onefile, args.clean)

    target = exe_path(args.onefile)
    if not target.is_file():
        print(f"\n构建产物缺失：{target}")
        return 1
    print(f"\n构建完成：{target}（{target.stat().st_size / 1048576:.1f} MB）")

    if args.skip_test:
        print("已跳过自检。")
    else:
        print("\n运行打包产物的自检 ...")
        result = run_selftest(args.onefile)
        report = result.get("report") or {}
        checks = report.get("checks", []) if isinstance(report, dict) else []
        for check in checks:
            mark = "OK " if check.get("ok") else "FAIL"
            detail = check.get("bytes", check.get("count", check.get("error", "")))
            print(f"  [{mark}] {check.get('name')}  {detail}")
        if not result.get("ok"):
            print(f"\n自检未通过：{result.get('error') or '详见报告'}")
            print(f"报告：{result.get('report')}")
            return 1
        print(f"自检通过（{result.get('elapsed')}s）")

    if not args.no_zip:
        removed = clean_stale_archives()
        for name in removed:
            print(f"清理旧分发包：{name}")
        archive = make_zip(args.onefile, version)
        print(f"分发包：{archive}（{archive.stat().st_size / 1048576:.1f} MB）")

    if args.install:
        print("\n创建桌面快捷方式 ...")
        completed = subprocess.run(
            [sys.executable, str(ROOT / "install_windows.py"), "--target", str(target)],
            cwd=str(ROOT),
        )
        if completed.returncode != 0:
            print("快捷方式创建失败。")
            return completed.returncode
        print("桌面与开始菜单快捷方式已就绪。")

    print("\n完成。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
