"""前端静态校验：id 引用、重复 id、脚本语法。

纯文本检查不需要浏览器；JS 语法检查在装了 node 的机器上跑，没装就跳过。
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parent.parent / "zgent" / "web"
INDEX = WEB / "index.html"
APP_SCRIPTS = (
    "app-core.js",
    "app-rail.js",
    "app-composer.js",
    "app-bench.js",
    "app-intro.js",
    "app-boot.js",
)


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
        'id="modelTrigger"',
        'id="mmEffort"',
        'id="permissionTrigger"',
        'id="runMode"',
        'id="ctxMeter"',
        'id="ctxPop"',
        'id="ctxInput"',
        'id="attachBtn"',
        'id="queue"',
        'id="palette"',
        'id="trailList"',
        'id="todoDock"',
        'id="workspaceWelcome"',
        'id="welcomeChoose"',
        'id="welcomeModel"',
        'id="welcomeWorkspaceState"',
        'id="welcomeChatState"',
        'id="userEntry"',
        'id="userName"',
        'id="userAvatar"',
        'id="userLogout"',
        'id="userPopover"',
        'id="userSettings"',
        'id="authGate"',
        'id="authShell"',
        'id="authIntro"',
        'id="authResetRow"',
        'id="authForm"',
        'id="authEmail"',
        'id="authPassword"',
        'id="authConfirmRow"',
        'id="authSubmit"',
        'id="authReset"',
        'id="settingsModal"',
        'id="settingsFrame"',
        'id="workspaceModal"',
        'id="wsPath"',
        'id="wsConfirm"',
        'id="wsNative"',
        'id="fileTree"',
        'id="filesMeta"',
        'id="filesCollapse"',
        'id="filePreviewPane"',
        'id="previewResizer"',
        'id="benchResizer"',
        'id="previewCopy"',
        'id="previewWrap"',
        'id="previewMarkdown"',
        'id="intro"',
        'id="introOver"',
        'id="introTitle"',
        'id="introSub"',
    ):
        assert marker in html, f"界面缺少 {marker}"


def test_app_scripts_are_loaded(html: str):
    for name in APP_SCRIPTS:
        assert f'src="/{name}"' in html, f"index.html 没有加载 {name}"


def test_no_duplicate_top_level_declarations():
    """五个 app 脚本共享同一个全局作用域，后加载的声明会静默覆盖先加载的。

    真实事故：app-core.js 和 app-bench.js 都声明了 renderMarkdown，
    于是对话消息被套上了预览面板那套渲染器——表格、分割线、代码块复制按钮全丢，
    还连带把对话字号压成预览的 13px。名字撞车不会有任何报错，只能靠这条断言拦住。
    """
    pattern = re.compile(
        r"^(?:async\s+)?function\s+([A-Za-z_$][\w$]*)|^(?:const|let|var)\s+([A-Za-z_$][\w$]*)",
        re.M,
    )
    owners: dict[str, list[str]] = {}
    for name in APP_SCRIPTS:
        source = (WEB / name).read_text(encoding="utf-8")
        for match in pattern.finditer(source):
            identifier = match.group(1) or match.group(2)
            owners.setdefault(identifier, []).append(name)
    clashes = {key: sorted(set(value)) for key, value in owners.items() if len(value) > 1}
    assert not clashes, f"app 脚本之间有同名顶层声明，后加载的会覆盖先加载的：{clashes}"


def test_chat_and_preview_markdown_renderers_are_separate():
    """对话与预览各用各的 Markdown 渲染器，缺一个就是界面退化。"""
    core = (WEB / "app-core.js").read_text(encoding="utf-8")
    bench = (WEB / "app-bench.js").read_text(encoding="utf-8")
    assert "function renderMarkdown(" in core
    assert "function renderPreviewMarkdown(" in bench
    assert "function renderMarkdown(" not in bench, "预览渲染器不能占用对话渲染器的名字"
    assert "renderPreviewMarkdown(data.content)" in bench
    # 对话渲染器必须真的带表格与可复制代码块，否则修好了名字也没恢复能力。
    assert 'class="table-scroll"' in core
    assert "data-copy-code" in core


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


def test_desktop_icon_covers_all_sizes():
    """桌面 / 任务栏 / Alt+Tab 读的是 ico，不是 svg。

    只塞一个 192px 尺寸时 Windows 只能自己缩放，20px 以下糊成一团；而且这条链路
    和网页图标是两套资源，很容易「改了 svg、桌面还是旧的」。这里把多尺寸和两处
    接线一起钉住。
    """
    ico = WEB / "icon.ico"
    assert ico.is_file(), "缺少 zgent/web/icon.ico：桌面图标没跟上网页图标"

    data = ico.read_bytes()
    assert data[:4] == b"\x00\x00\x01\x00", "不是合法的 ICO 头"
    count = int.from_bytes(data[4:6], "little")
    sizes = {data[6 + i * 16] or 256 for i in range(count)}
    for need in (16, 32, 48, 256):
        assert need in sizes, f"ico 里没有 {need}px 这一档（现有 {sorted(sizes)}）"

    # 打包脚本要优先用这份多尺寸 ico，而不是退回单尺寸 PNG 包装
    spec = (WEB.parent.parent / "Zgent.spec").read_text(encoding="utf-8")
    assert 'web" / "icon.ico"' in spec, "Zgent.spec 没优先取多尺寸 ico"

    # 快捷方式脚本要认 exe 同目录的 Zgent.ico，这样换图标不用重新打包
    ps1 = (WEB.parent.parent / "install-shortcut.ps1").read_text(encoding="utf-8")
    assert "$AppName.ico" in ps1, "install-shortcut.ps1 没找 exe 同目录的 Zgent.ico"
    assert 'IconLocation = "$iconPath,0"' in ps1


def test_service_worker_uses_network_first_for_assets():
    """改完前端必须刷新就能看到，否则老缓存会把新界面挡住。"""
    sw = (WEB / "sw.js").read_text(encoding="utf-8")
    assert "isShellAsset" in sw
    # 只校验缓存名符合版本化命名，不钉死具体版本号：每次改前端都会递增它，
    # 断言写死版本会让这个测试变成"改了就红"的噪音。
    assert re.search(r'const CACHE = "zgent-shell-v\d+"', sw)


def test_workspace_groups_can_collapse():
    """工作区分组必须能收起 / 展开会话列表，且状态持久化，否则左栏无法收缩。"""
    rail = (WEB / "app-rail.js").read_text(encoding="utf-8")
    boot = (WEB / "app-boot.js").read_text(encoding="utf-8")
    assert 'data-act="toggle-group"' in rail, "工作区行缺少折叠箭头"
    assert "function toggleGroupCollapse" in rail
    assert "zgent.collapsedGroups" in rail, "收起状态没有持久化"
    assert 'act === "toggle-group"' in boot, "点击箭头没有接上切换逻辑"
    # 整行点击都应折叠 / 展开，而不是只认小箭头；切换工作区改由会话项或底部菜单承担。
    assert "activateProject(id);" not in boot, "工作区整行点击应折叠而非切换工作区"


def test_context_budget_is_editable_inline():
    """点左下角徽标就能改预算，不必跳去设置页再跳回来。"""
    html = (WEB / "index.html").read_text(encoding="utf-8")
    for name in ("ctxPop", "ctxInput", "ctxPresets", "ctxPopSave", "ctxPopNow"):
        assert f'id="{name}"' in html, f"上下文面板缺少 {name}"

    core = (WEB / "app-core.js").read_text(encoding="utf-8")
    assert "function saveCtxBudget" in core
    assert "function toggleCtxPop" in core
    # 保存必须真的写回后端，否则只是一次性的前端数字游戏
    assert 'apiPost("/api/settings", { context_tokens: value })' in core

    boot = (WEB / "app-boot.js").read_text(encoding="utf-8")
    assert '$("ctxMeter").addEventListener' in boot
    assert '$("ctxPopSave").addEventListener' in boot


def test_intro_is_served_and_cached():
    """开场动画脚本要有路由、要在 index.html 里加载、也要进 SW 的 shell。"""
    server = (WEB.parent / "server.py").read_text(encoding="utf-8")
    assert '"app-intro.js"' in server, "server.py 的 APP_SCRIPTS 没有注册 app-intro.js"
    sw = (WEB / "sw.js").read_text(encoding="utf-8")
    assert '"/app-intro.js"' in sw, "sw.js 的 SHELL 没有带上 app-intro.js"


def test_intro_never_blocks_startup():
    """开场动画不能把启动卡住：必须可跳过、有硬超时、且不 await 在 boot() 前面。"""
    intro = (WEB / "app-intro.js").read_text(encoding="utf-8")
    for marker in ("INTRO_HARD_CAP_MS", "introReducedMotion", "introWanted"):
        assert marker in intro, f"开场动画缺少兜底：{marker}"
    boot = (WEB / "app-boot.js").read_text(encoding="utf-8")
    # 登录卡必须拆成准备 / 呈现两步，否则首次打开时表单会提前露在遮罩底下
    assert "function prepareAuthGate" in boot
    assert "function revealAuthGate" in boot
    # 已登录分支里 boot() 必须先于 await intro，动画与启动并行
    assert boot.index("await boot();") < boot.index("await intro;")


def test_intro_toggle_exists_in_settings():
    """设置里要能关掉开场动画。"""
    settings_html = (WEB / "settings.html").read_text(encoding="utf-8")
    settings_js = (WEB / "settings.js").read_text(encoding="utf-8")
    assert 'id="introChoice"' in settings_html
    assert 'data-intro-choice="on"' in settings_html
    assert 'data-intro-choice="off"' in settings_html
    assert "function setIntroDefault" in settings_js
    assert '"zgent.intro"' in settings_js


INTRO_HARNESS = r"""
const fs = require("fs");
const source = fs.readFileSync(process.argv[2], "utf8");
const store = new Map();
const localStorage = {
  getItem: (key) => (store.has(key) ? store.get(key) : null),
  setItem: (key, value) => store.set(key, String(value)),
  removeItem: (key) => store.delete(key),
};
let reduced = false;
const matchMedia = () => ({ matches: reduced, addEventListener() {} });
const document = { getElementById: () => null };
const $ = (id) => document.getElementById(id);
const api = new Function(
  "localStorage", "matchMedia", "document", "$", "setTimeout", "clearTimeout",
  source + `
return {
  INTRO_LINES, INTRO_PREF_KEY, INTRO_DAY_KEY,
  introToday, introWanted, introPlayedToday, introMarkPlayedToday,
  introLineIndex, introDailyLine, introNickname, introGreeting, introSceneFor,
};`
)(localStorage, matchMedia, document, $, setTimeout, clearTimeout);
const reset = () => store.clear();
const setReduced = (value) => { reduced = value; };

const out = {};
const day = (offset) => { const d = new Date(2026, 11, 8); d.setDate(d.getDate() + offset); return d; };

out.poolSize = api.INTRO_LINES.length;
out.unique = new Set(api.INTRO_LINES).size;
out.sameDaySameSeed = api.introLineIndex(day(0), "zjh") === api.introLineIndex(day(0), "zjh");
out.otherSeedDiffers = api.introLineIndex(day(0), "zjh") !== api.introLineIndex(day(0), "someone-else")
  || api.introLineIndex(day(1), "zjh") !== api.introLineIndex(day(1), "someone-else");
out.rotates = new Set(Array.from({ length: 365 }, (_, i) => api.introDailyLine("zjh", day(i)))).size;
out.inRange = Array.from({ length: 400 }, (_, i) => api.introLineIndex(day(i), "zjh"))
  .every((index) => Number.isInteger(index) && index >= 0 && index < api.INTRO_LINES.length);
out.nickname = api.introNickname({ email: "zjh@example.com" });
out.nicknameEmpty = api.introNickname(null);
out.greetings = [0, 6, 12, 15, 22].map((hour) => api.introGreeting(new Date(2026, 11, 8, hour, 0)));

reset();
out.sceneReturn = api.introSceneFor({ authenticated: true });
api.introMarkPlayedToday();
out.sceneReturnAgain = api.introSceneFor({ authenticated: true });
out.sceneFirst = api.introSceneFor({ authenticated: false, mode: "setup" });
out.sceneLogin = api.introSceneFor({ authenticated: false, mode: "login" });
localStorage.setItem(api.INTRO_PREF_KEY, "off");
out.sceneOff = api.introSceneFor({ authenticated: true });
reset();
setReduced(true);
out.sceneReduced = api.introSceneFor({ authenticated: false, mode: "setup" });

process.stdout.write(JSON.stringify(out));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="没装 node，跳过开场动画行为检查")
def test_intro_behaviour(tmp_path: Path):
    """在 node 里跑真实脚本：文案池、每日选句的确定性、三个场景的判定。"""
    harness = tmp_path / "intro-harness.js"
    harness.write_text(INTRO_HARNESS, encoding="utf-8")
    result = subprocess.run(
        ["node", str(harness), str(WEB / "app-intro.js")],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, f"开场动画脚本跑不起来：{result.stderr}"
    data = json.loads(result.stdout)

    assert data["poolSize"] >= 12, "文案池太小，几天就重复了"
    assert data["unique"] == data["poolSize"], "文案池里有重复句子"
    assert data["inRange"], "选句下标越界"
    assert data["sameDaySameSeed"], "同一用户同一天必须永远同一句"
    assert data["otherSeedDiffers"], "不同用户应该看到不同的句子"
    assert data["rotates"] >= 8, f"一年下来只用到 {data['rotates']} 句，轮换没生效"
    assert data["nickname"] == "zjh"
    assert data["nicknameEmpty"] == ""
    assert data["greetings"] == ["凌晨好", "早上好", "中午好", "下午好", "晚上好"]

    assert data["sceneReturn"] == "return", "老用户第一次打开当天应该播动画"
    assert data["sceneReturnAgain"] is None, "同一天不该重复播"
    assert data["sceneFirst"] == "first", "无账户时应该播首次欢迎"
    assert data["sceneLogin"] is None, "已注册但登出时不该播"
    assert data["sceneOff"] is None, "设置里关掉后不该播"
    assert data["sceneReduced"] is None, "减少动态效果时不该播"
