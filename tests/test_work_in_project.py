"""「在项目里工作」功能的行为约定。

- create_directory 能在项目里建多级文件夹，幂等且经过路径守卫。
- work_in_project 开启时文件/命令工具直接落在项目根，.zgent/ 写保护。
- 路径守卫仍然拦截逃出项目根；权限模式照常生效。
- 设置按项目保存，其他项目不会自动继承开启状态。
"""

from __future__ import annotations

import asyncio
import json
import threading
from pathlib import Path
from urllib.request import Request, urlopen

import pytest

from zgent.config import Config
from zgent.server import ZgentServer
from zgent.tools.builtin import build_tools
from zgent.tools.gateway import DEFAULT_POLICIES, ToolGateway
from zgent.tools.todo import TodoList
from zgent.types import ToolCall
from zgent.workspace import Workspace


def _call(registry, name, args):
    return asyncio.run(
        registry.invoke(ToolCall(id="t1", name=name, arguments=json.dumps(args)))
    )


# ------------------------------------------------------------------ Workspace


def test_workspace_create_directory_is_guarded_and_idempotent(tmp_path: Path):
    ws = Workspace(tmp_path)
    assert ws.create_directory("src/utils") == "src/utils"
    assert (tmp_path / "src" / "utils").is_dir()
    # 幂等：重复创建返回同样的相对路径，不报错
    assert ws.create_directory("src/utils") == "src/utils"
    # 不能盖在已存在的文件上
    ws.write_file("note.txt", "x")
    with pytest.raises(IsADirectoryError):
        ws.create_directory("note.txt")
    # 越界被拒绝
    with pytest.raises(PermissionError):
        ws.create_directory("../outside")


def test_workspace_write_blocklist_protects_state_dir(tmp_path: Path):
    ws = Workspace(tmp_path, write_blocklist=(".zgent",))
    (tmp_path / ".zgent").mkdir()
    (tmp_path / ".zgent" / "settings.json").write_text("secret = 1", encoding="utf-8")

    with pytest.raises(PermissionError):
        ws.write_file(".zgent/settings.json", "hacked = True")
    with pytest.raises(PermissionError):
        ws.create_directory(".zgent/workspace")
    with pytest.raises(PermissionError):
        ws.edit_file(".zgent/settings.json", "secret = 1", "hacked = True")

    # 读取不受影响，普通路径不受影响
    assert "secret" in ws.read_file(".zgent/settings.json")
    assert ws.write_file("app.py", "x = 1") == "app.py"


# ------------------------------------------------------------------ build_tools


def test_build_tools_work_in_project_roots_at_project(tmp_path: Path):
    project = tmp_path / "proj"
    project.mkdir()
    sandbox = tmp_path / "sandbox"

    registry = build_tools(sandbox, TodoList(), project_dir=project, work_in_project=True)
    names = registry.names()
    # 项目模式：不再需要只读项目工具，文件/命令直接落在项目根
    assert "list_project" not in names
    assert {"list_files", "read_file", "write_file", "edit_file", "create_directory", "run_command"} <= set(names)

    assert "已创建" in _call(registry, "create_directory", {"path": "src/utils"})
    assert (project / "src" / "utils").is_dir()
    assert "已写入" in _call(registry, "write_file", {"path": "src/utils/main.py", "content": "print(1)\n"})
    assert (project / "src" / "utils" / "main.py").is_file()
    # 沙箱不被触碰（项目模式下甚至不会创建）
    assert not sandbox.exists() or not any(sandbox.iterdir())

    # .zgent/ 写保护，但读取正常
    (project / ".zgent").mkdir()
    (project / ".zgent" / "settings.json").write_text("{}", encoding="utf-8")
    assert "受保护" in _call(registry, "write_file", {"path": ".zgent/settings.json", "content": "{}"})
    assert "settings.json" in _call(registry, "list_files", {"path": ".zgent"})

    # 逃出项目被拒绝
    assert "越界" in _call(registry, "write_file", {"path": "../escape.txt", "content": "x"})
    assert not (tmp_path / "escape.txt").exists()


def test_build_tools_project_mode_falls_back_without_valid_project(tmp_path: Path):
    sandbox = tmp_path / "sandbox"
    registry = build_tools(sandbox, TodoList(), project_dir=tmp_path / "missing", work_in_project=True)
    # 项目目录无效 → 退回沙箱模式；只读项目工具因目录不存在也会被跳过
    names = registry.names()
    assert "list_project" not in names
    assert {"list_files", "read_file", "create_directory", "run_command"} <= set(names)
    assert "已写入" in _call(registry, "write_file", {"path": "a.md", "content": "x"})
    assert (sandbox / "a.md").is_file()


def test_build_tools_default_stays_in_sandbox(tmp_path: Path):
    project = tmp_path / "proj"
    project.mkdir()
    sandbox = tmp_path / "sandbox"
    registry = build_tools(sandbox, TodoList(), project_dir=project)  # 默认 work_in_project=False
    assert "list_project" in registry.names()
    assert "已写入" in _call(registry, "write_file", {"path": "a.md", "content": "x"})
    assert (sandbox / "a.md").is_file()
    assert not (project / "a.md").exists()


# ------------------------------------------------------------------ 权限策略


def test_create_directory_policy_and_readonly_block(tmp_path: Path):
    policy = DEFAULT_POLICIES["create_directory"]
    assert policy.risk == "medium"
    assert policy.side_effect
    assert policy.retryable is False

    registry = build_tools(tmp_path, TodoList())
    gateway = ToolGateway(registry, read_only=True)
    outcome = asyncio.run(gateway.invoke("create_directory", {"path": "x"}))
    assert not outcome.ok
    assert "只读模式" in outcome.error


# ------------------------------------------------------------------ 配置持久化


def test_config_work_in_project_roundtrip(tmp_path: Path):
    assert Config().work_in_project is False

    config = Config(workspace=tmp_path)
    config.work_in_project = True
    config.save_settings()

    loaded = Config.from_env(tmp_path)
    assert loaded.work_in_project is True

    # 字符串值也会被转成布尔（设置页传来的是勾选框）
    config.settings_path.write_text(json.dumps({"work_in_project": "on"}), encoding="utf-8")
    assert Config.from_env(tmp_path).work_in_project is True


def test_config_for_project_does_not_inherit_work_flag(tmp_path: Path):
    source = tmp_path / "src"
    source.mkdir()
    config = Config(workspace=source)
    config.work_in_project = True
    config.save_settings()

    target = tmp_path / "target"
    target.mkdir()
    derived = config.for_project(target)
    # 新项目默认沙箱模式，不会自动被污染
    assert derived.work_in_project is False


# ------------------------------------------------------------------ 服务器接线


def _start(tmp_path: Path) -> tuple[ZgentServer, str]:
    config = Config(workspace=tmp_path, provider="mock")
    server = ZgentServer(("127.0.0.1", 0), config)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def _post_json(base: str, path: str, payload: dict) -> dict:
    request = Request(
        base + path,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=20) as response:
        return json.loads(response.read())


def _get_json(base: str, path: str) -> dict:
    with urlopen(base + path, timeout=20) as response:
        return json.loads(response.read())


def test_settings_api_persists_and_exposes_work_in_project(tmp_path: Path):
    server, base = _start(tmp_path)
    try:
        saved = _post_json(base, "/api/settings", {
            "provider": "mock",
            "work_in_project": True,
        })
        assert saved["work_in_project"] is True

        stored = json.loads((tmp_path / ".zgent" / "settings.json").read_text(encoding="utf-8"))
        assert stored["work_in_project"] is True

        # 保存后 work_root 指向项目根，bootstrap 跟随
        bootstrap = _get_json(base, "/api/bootstrap")
        assert bootstrap["work_in_project"] is True
        assert Path(bootstrap["work_root"]).resolve() == tmp_path.resolve()
    finally:
        server.shutdown()
        server.server_close()