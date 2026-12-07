"""前端静态校验：id 引用、重复 id、脚本语法。

纯文本检查不需要浏览器；JS 语法检查在装了 node 的机器上跑，没装就跳过。
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parent.parent / "zgent" / "web"
INDEX = WEB / "index.html"
APP_SCRIPTS = ("app-core.js", "app-rail.js", "app-composer.js", "app-bench.js", "app-boot.js")


@pytest.fixture(scope="module")
def html() -> str:
    return INDEX.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def app_js() -> str:
    return "\n".join((WEB / name).read_text(encoding="utf-8") for name in APP_SCRIPTS)


def test_every_js_id_reference_exists(html: str, app_js: str):
    dom_ids = set(re.findall(r'id="([^"]+)"', html))
    used = set(re.findall(r'\$\("([^"]+)"\)', html + "\n" + app_js))
    missing = sorted(used - dom_ids)
    assert not missing, f"JS 引用了不存在的 id：{missing}"


def test_no_duplicate_ids(html: str):
    ids = re.findall(r'id="([^"]+)"', html)
    dupes = sorted({name for name in ids if ids.count(name) > 1})
    assert not dupes, f"重复的 id：{dupes}"


def test_settings_page_ids_exist(html: str):
    settings_html = (WEB / "settings.html").read_text(encoding="utf-8")
    settings_js = (WEB / "settings.js").read_text(encoding="utf-8")
    dom_ids = set(re.findall(r'id="([^"]+)"', settings_html))
    used = set(re.findall(r'\$\("([^"]+)"\)', settings_js))
    missing = sorted(used - dom_ids)
    assert not missing, f"settings.js 引用了不存在的 id：{missing}"


def test_new_ui_hooks_are_present(html: str):
    """左栏入口、输入区标准件与工作台入口，缺一个就是界面退化。"""
    for marker in (
        'id="newTask"',
        'id="projectList"',
        'id="userEntry"',
        'id="modelTrigger"',
        'id="effortTrigger"',
        'id="permissionTrigger"',
        'id="runMode"',
        'id="ctxMeter"',
        'id="webToggle"',
        'id="attachBtn"',
        'id="queue"',
        'id="palette"',
        'id="trailList"',
        'id="todoDock"',
    ):
        assert marker in html, f"界面缺少 {marker}"


def test_app_scripts_are_loaded(html: str):
    for name in APP_SCRIPTS:
        assert f'src="/{name}"' in html, f"index.html 没有加载 {name}"


@pytest.mark.skipif(shutil.which("node") is None, reason="没装 node，跳过 JS 语法检查")
def test_inline_scripts_parse(tmp_path: Path, html: str):
    scripts = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", html, re.S)
    assert scripts, "index.html 里应该有内联脚本"
    for index, body in enumerate(scripts):
        if not body.strip():
            continue
        target = tmp_path / f"inline{index}.js"
        target.write_text(body, encoding="utf-8")
        result = subprocess.run(
            ["node", "--check", str(target)], capture_output=True, text=True
        )
        assert result.returncode == 0, f"script#{index} 语法错误：{result.stderr}"


@pytest.mark.skipif(shutil.which("node") is None, reason="没装 node，跳过 JS 语法检查")
def test_external_scripts_parse():
    for name in ("settings.js", "sw.js", *APP_SCRIPTS):
        result = subprocess.run(
            ["node", "--check", str(WEB / name)], capture_output=True, text=True
        )
        assert result.returncode == 0, f"{name} 语法错误：{result.stderr}"


def test_service_worker_uses_network_first_for_assets():
    """改完前端必须刷新就能看到，否则老缓存会把新界面挡住。"""
    sw = (WEB / "sw.js").read_text(encoding="utf-8")
    assert "isShellAsset" in sw
    assert "zgent-shell-v11" in sw
