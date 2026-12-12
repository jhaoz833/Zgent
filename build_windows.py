"""构建 Zgent 桌面版：PyInstaller 打包 -> 跑一次自检 -> 产出可分发 zip。

用法：

```bash
python build_windows.py             # onedir（启动快、便于排查，推荐）
python build_windows.py --installer # 额外产出 Inno Setup 安装包
python build_windows.py --onefile   # 单文件 exe
python build_windows.py --skip-test # 跳过自检（不建议）
```

自检这一步很关键：很多"打包成功"的 exe 其实根本没把静态资源带进去，
或者一启动就崩。这里直接跑打包出来的 exe，让它自己起服务、打一遍接口，
把报告写回磁盘再判定成败。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from datetime import datetime, timezone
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
    patterns = ("Zgent*.zip", "Zgent*setup.exe")
    for pattern in patterns:
        for path in sorted(DIST.glob(pattern)):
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


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_default_update_config(onefile: bool, manifest_url: str, channel: str) -> Path | None:
    """把默认更新源放进发布目录；首次启动时由桌面版复制到用户数据目录。"""
    if onefile or not manifest_url:
        return None
    target = DIST / "Zgent" / "update.default.json"
    target.write_text(
        json.dumps(
            {"manifest_url": manifest_url, "channel": channel},
            ensure_ascii=False,
            indent=2,
        ) + "\n",
        encoding="utf-8",
    )
    return target


def active_key_id() -> str:
    """更新公钥的 key_id 来自 zgent/update_keys.py（由 gen_update_key.py 写入）。"""
    try:
        from zgent.update_keys import ACTIVE_KEY_ID
    except ImportError:
        return ""
    return str(ACTIVE_KEY_ID or "").strip()


def write_update_manifest(
    archive: Path,
    version: str,
    release_url: str = "",
    notes: str = "",
    min_version: str = "",
    channel: str = "stable",
    key_id: str = "",
) -> Path:
    """生成可直接上传到 GitHub Releases 的 latest.json。"""
    if not release_url:
        repo = os.environ.get("ZGENT_GITHUB_REPO", "").strip().strip("/")
        if repo:
            release_url = (
                f"https://github.com/{repo}/releases/download/v{version}/{archive.name}"
            )
    payload = {
        "schema": 2,
        "key_id": key_id or active_key_id(),
        "version": version,
        "url": release_url,
        "sha256": sha256_file(archive),
        "notes": notes,
        "min_version": min_version,
        "channel": channel,
        "size": archive.stat().st_size,
        "published_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    target = DIST / "latest.json"
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return target


def publish_icon(target: Path) -> Path | None:
    """把多尺寸 ico 放到 exe 旁边，供快捷方式引用。

    exe 内嵌的图标在打包时就固化了，换图标等于要重新打包。把 ico 单独摆一份在
    exe 同目录，install-shortcut.ps1 会优先用它，于是「换图标」只要替换这个文件
    再重跑一次快捷方式脚本，不用等几分钟的重新打包。
    """
    source = ROOT / "zgent" / "web" / "icon.ico"
    if not source.is_file():
        return None
    destination = target.parent / "Zgent.ico"
    shutil.copyfile(source, destination)
    return destination


def find_iscc() -> Path | None:
    """找 Inno Setup 的编译器：先看 PATH，再看几个常见安装位置。"""
    found = shutil.which("ISCC") or shutil.which("iscc")
    if found:
        return Path(found)
    candidates = [
        Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "Inno Setup 6" / "ISCC.exe",
        Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Inno Setup 6" / "ISCC.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def build_installer(version: str) -> Path | None:
    """用 Inno Setup 把 dist/Zgent 打成真正的安装包（可选步骤，缺 ISCC 就跳过）。"""
    script = ROOT / "installer" / "zgent.iss"
    if not script.is_file():
        print(f"提示：没有找到安装脚本 {script}，跳过安装包。")
        return None
    iscc = find_iscc()
    if iscc is None:
        print("提示：没有找到 Inno Setup（ISCC.exe），跳过安装包。")
        print("      需要的话装一次：winget install JRSoftware.InnoSetup")
        return None
    command = [str(iscc), f"/DAppVersion={version}", f"/O{DIST}", str(script)]
    print("运行：", " ".join(command))
    subprocess.run(command, check=True, cwd=str(ROOT))
    target = DIST / f"Zgent-{version}-win-x64-setup.exe"
    if not target.is_file():
        print(f"安装包没有产出：{target}")
        return None
    return target


def main() -> int:
    parser = argparse.ArgumentParser(description="构建 Zgent Windows 桌面版")
    parser.add_argument("--onefile", action="store_true", help="打包成单个 exe")
    parser.add_argument("--skip-test", action="store_true", help="跳过打包后的自检")
    parser.add_argument("--no-zip", action="store_true", help="不产出分发 zip")
    parser.add_argument("--install", action="store_true", help="构建后创建桌面与开始菜单快捷方式")
    parser.add_argument("--installer", action="store_true", help="额外产出 Inno Setup 安装包（需要 Inno Setup 6.6+）")
    parser.add_argument("--clean", action="store_true", help="构建前清空 PyInstaller 缓存")
    parser.add_argument("--release-url", default="", help="更新包下载地址；留空则按 ZGENT_GITHUB_REPO 生成")
    parser.add_argument("--update-source", default="", help="随包发布的默认更新源（latest.json 地址）")
    parser.add_argument("--notes", default="", help="更新说明，写入 latest.json")
    parser.add_argument("--min-version", default="", help="低于该版本的用户会被标记为必须更新")
    parser.add_argument("--channel", default="stable", choices=["stable", "beta"], help="更新渠道")
    parser.add_argument(
        "--key-id",
        default="",
        help="更新清单的签名密钥 ID；留空取 zgent/update_keys.py 的 ACTIVE_KEY_ID",
    )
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

    icon = publish_icon(target)
    if icon:
        print(f"快捷方式图标：{icon}（换图标只需替换它并重跑 install-shortcut.bat）")
    else:
        print("提示：没找到 zgent/web/icon.ico，快捷方式会退回 exe 内嵌图标。")

    update_source = args.update_source.strip()
    if not update_source:
        repo = os.environ.get("ZGENT_GITHUB_REPO", "").strip().strip("/")
        if repo:
            update_source = f"https://github.com/{repo}/releases/latest/download/latest.json"
    default_config = write_default_update_config(args.onefile, update_source, args.channel)
    if default_config:
        print(f"默认更新源：{default_config}")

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
        manifest = write_update_manifest(
            archive,
            version,
            release_url=args.release_url,
            notes=args.notes,
            min_version=args.min_version,
            channel=args.channel,
            key_id=args.key_id,
        )
        print(f"更新清单：{manifest}")
        manifest_data = json.loads(manifest.read_text(encoding="utf-8"))
        if not manifest_data.get("url"):
            print("提示：清单没有单独下载地址，客户端会使用同目录下的同名 zip；")
            print("      上传 Release 时把 zip 和 latest.json 放在一起即可。")
        if not manifest_data.get("key_id"):
            print("提示：还没有配置更新签名密钥，发布流水线会在签名步骤失败；")
            print("      先运行 python scripts/gen_update_key.py --install-public")

    if args.installer:
        if args.onefile:
            print("提示：安装包基于目录版产物（dist/Zgent），--onefile 不产出安装包。")
        else:
            try:
                setup = build_installer(version)
            except subprocess.CalledProcessError as exc:
                print(f"\n安装包编译失败（ISCC 退出码 {exc.returncode}），详见上面的编译日志。")
                return 1
            if setup:
                print(f"安装包：{setup}（{setup.stat().st_size / 1048576:.1f} MB）")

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
