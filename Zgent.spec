# -*- mode: python ; coding: utf-8 -*-
"""Zgent 桌面版打包脚本。

路径全部相对本文件解析（SPECPATH），换一台机器直接可用；图标与 Windows
版本资源都在构建时生成，仓库里不需要预置任何二进制文件。

环境变量：
  ZGENT_ONEFILE=1   打成单文件 exe（默认 onedir 目录，启动更快、更好排查）
"""

import os
import re
import struct
from pathlib import Path

ROOT = Path(SPECPATH).resolve()  # noqa: F821 - PyInstaller 注入的全局变量
BUILD = ROOT / "build"
ONEFILE = os.environ.get("ZGENT_ONEFILE", "").strip().lower() in {"1", "true", "yes", "on"}


def read_version() -> str:
    """从源码里读版本号，避免打包时还要 import 一遍包。"""
    source = (ROOT / "zgent" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'__version__\s*=\s*["\']([^"\']+)["\']', source)
    return match.group(1) if match else "0.0.0"


def make_icon() -> str:
    """取多尺寸 ICO 给 exe 内嵌。

    优先用 zgent/web/icon.ico —— 它由 icon.svg 渲染、含 16/24/32/48/64/128/256
    七个尺寸，任务栏、资源管理器大图标、Alt+Tab 各取所需。
    只有它缺失时才退回「把 192px PNG 包成单尺寸 ICO」的老做法：那样 Windows
    只能自己缩放，20px 以下会糊。
    """
    target = BUILD / "zgent.ico"
    target.parent.mkdir(parents=True, exist_ok=True)

    multi = ROOT / "zgent" / "web" / "icon.ico"
    if multi.is_file() and multi.stat().st_size > 0:
        target.write_bytes(multi.read_bytes())
        return str(target)

    png = (ROOT / "zgent" / "web" / "icon-192.png").read_bytes()
    header = struct.pack("<HHH", 0, 1, 1)
    entry = struct.pack("<BBBBHHII", 192, 192, 0, 0, 1, 32, len(png), 22)
    target.write_bytes(header + entry + png)
    return str(target)


VERSION_INFO = """VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=({v0}, {v1}, {v2}, 0),
    prodvers=({v0}, {v1}, {v2}, 0),
    mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)
  ),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'Zgent'),
      StringStruct('FileDescription', 'Zgent Agent Harness'),
      StringStruct('FileVersion', '{version}'),
      StringStruct('InternalName', 'Zgent'),
      StringStruct('LegalCopyright', 'MIT'),
      StringStruct('OriginalFilename', 'Zgent.exe'),
      StringStruct('ProductName', 'Zgent'),
      StringStruct('ProductVersion', '{version}'),
    ])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""


def write_version_info(version: str) -> str:
    """生成 Windows 版本资源文件，让"属性"里能看到版本号。"""
    parts = version.split(".")
    numbers = [int(item) if item.isdigit() else 0 for item in (parts + ["0", "0", "0"])[:3]]
    target = BUILD / "version_info.txt"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        VERSION_INFO.format(version=version, v0=numbers[0], v1=numbers[1], v2=numbers[2]),
        encoding="utf-8",
    )
    return str(target)


VERSION = read_version()
ICON = make_icon()
VERSION_FILE = write_version_info(VERSION)

datas = [(str(ROOT / "zgent" / "web"), "zgent/web"), (str(ROOT / "skills"), "skills")]
binaries = []
hiddenimports = ["webview.platforms.edgechromium"]

# 只保留 Windows 上真正用得上的 WebView 后端（Edge Chromium）。
#
# pywebview 自带 qt / gtk / cef / cocoa / android 五个后端，PyInstaller 做静态
# 分析时会把它们全部算进来，于是 PyQt5（含 conda 的 QtWebEngineCore 107MB）、
# GTK、pyobjc 一起被打进包里，产物轻松上 GB；numpy / matplotlib / sphinx 这些
# 又顺着同一条链被拖进来。这里显式排掉，剩下的包只有几十 MB。
excludes = [
    # 其它 WebView 后端
    "webview.platforms.qt",
    "webview.platforms.gtk",
    "webview.platforms.cef",
    "webview.platforms.cocoa",
    "webview.platforms.android",
    # 上面这些后端带来的 GUI 运行时
    "PyQt5",
    "PyQt6",
    "PySide2",
    "PySide6",
    "sip",
    "gi",
    "tkinter",
    "_tkinter",
    # 与本项目无关的科学计算 / 文档 / 测试栈（顺着同一条依赖链被带进来）
    "numpy",
    "matplotlib",
    "scipy",
    "pandas",
    "PIL",
    "IPython",
    "sphinx",
    "numpydoc",
    "babel",
    "jedi",
    "parso",
    "astroid",
    "tornado",
    "twisted",
    "notebook",
    "nbformat",
    "zmq",
    "pytest",
    "_pytest",
    "pip",
]

a = Analysis(
    [str(ROOT / "zgent" / "desktop.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

if ONEFILE:
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        name="Zgent",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=True,
        upx_exclude=[],
        runtime_tmpdir=None,
        console=False,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
        icon=ICON,
        version=VERSION_FILE,
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name="Zgent",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=True,
        console=False,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
        icon=ICON,
        version=VERSION_FILE,
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=True,
        upx_exclude=[],
        name="Zgent",
    )
