from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from install_windows import run

pytestmark = pytest.mark.skipif(
    sys.platform != "win32", reason="快捷方式安装是 Windows 专属能力"
)


def _read_target(link: Path) -> str:
    """用 WScript.Shell 读回 .lnk 的目标路径。"""
    # powershell -Command 之后的参数不会进 $args，只能直接拼进脚本里。
    quoted = str(link).replace("'", "''")
    script = (
        "$s = New-Object -ComObject WScript.Shell; "
        f"$c = $s.CreateShortcut('{quoted}'); "
        "Write-Output $c.TargetPath"
    )
    completed = subprocess.run(
        ["powershell", "-NoProfile", "-Command", script],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    )
    return (completed.stdout or "").strip()


def test_install_creates_desktop_and_start_menu_shortcuts(tmp_path):
    desktop = tmp_path / "desktop"
    programs = tmp_path / "programs"
    desktop.mkdir()
    programs.mkdir()
    target = Path(sys.executable)

    assert run(target, False, str(desktop), str(programs)) == 0

    desktop_link = desktop / "Zgent.lnk"
    programs_link = programs / "Zgent.lnk"
    assert desktop_link.is_file()
    assert programs_link.is_file()
    assert desktop_link.stat().st_size > 0
    assert _read_target(desktop_link) == str(target)


def test_install_creates_missing_target_directories(tmp_path):
    desktop = tmp_path / "nested" / "desktop"
    programs = tmp_path / "nested" / "programs"

    assert run(Path(sys.executable), False, str(desktop), str(programs)) == 0
    assert (desktop / "Zgent.lnk").is_file()
    assert (programs / "Zgent.lnk").is_file()


def test_uninstall_removes_shortcuts(tmp_path):
    desktop = tmp_path / "desktop"
    programs = tmp_path / "programs"
    desktop.mkdir()
    programs.mkdir()
    target = Path(sys.executable)

    assert run(target, False, str(desktop), str(programs)) == 0
    assert (desktop / "Zgent.lnk").is_file()

    assert run(target, True, str(desktop), str(programs)) == 0
    assert not (desktop / "Zgent.lnk").exists()
    assert not (programs / "Zgent.lnk").exists()


def test_missing_target_is_reported(tmp_path):
    desktop = tmp_path / "desktop"
    programs = tmp_path / "programs"
    desktop.mkdir()
    programs.mkdir()

    assert run(tmp_path / "nope.exe", False, str(desktop), str(programs)) == 2
    assert not (desktop / "Zgent.lnk").exists()
