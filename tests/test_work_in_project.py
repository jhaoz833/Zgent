"""项目目录即工作区：文件/命令直接落在项目根，.zgent/ 写保护。

- 不再创建 .zgent/workspace 沙箱。
- build_tools(project_dir=...) 直接以项目根注册文件/命令工具。
- 没有 project_dir 时退回显式 workspace（CLI 单测 / 离线场景）。
- 路径守卫拦截逃出项目根；权限模式照常生效。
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


def test_build_tools_roots_at_project(tmp_path: Path):
    project = tmp_path / "proj"
    project.mkdir()

    registry = build_tools(project, TodoList(), project_dir=project)
    names = registry.names()
    assert "list_project" not in names
    assert {
        "list_files",
        "read_file",
        "write_file",
        "edit_file",
        "create_directory",
        "run_command",
    } <= set(names)

    assert "已创建" in _call(registry, "create_directory", {"path": "src/utils"})
    assert (project / "src" / "utils").is_dir()
    assert "已写入" in _call(
        registry, "write_file", {"path": "src/utils/main.py", "content": "print(1)\n"}
    )
    assert (project / "src" / "utils" / "main.py").is_file()

    # .zgent/ 写保护，但读取正常
    (project / ".zgent").mkdir()
    (project / ".zgent" / "settings.json").write_text("{}", encoding="utf-8")
    assert "受保护" in _call(
        registry, "write_file", {"path": ".zgent/settings.json", "content": "{}"}
    )
    assert "settings.json" in _call(registry, "list_files", {"path": ".zgent"})

    # 逃出项目被拒绝
    assert "越界" in _call(
        registry, "write_file", {"path": "../escape.txt", "content": "x"}
    )
    assert not (tmp_path / "escape.txt").exists()


def test_build_tools_falls_back_to_explicit_workspace(tmp_path: Path):
    workspace = tmp_path / "workspace"
    registry = build_tools(workspace, TodoList())
    assert "已写入" in _call(registry, "write_file", {"path": "a.md", "content": "x"})
    assert (workspace / "a.md").is_file()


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


def test_server_uses_project_root_as_work_root(tmp_path: Path):
    server, base = _start(tmp_path)
    try:
        bootstrap = _get_json(base, "/api/bootstrap")
        assert Path(bootstrap["work_root"]).resolve() == tmp_path.resolve()
        assert "agent_root" not in bootstrap
        assert "work_in_project" not in bootstrap

        settings = _get_json(base, "/api/settings")
        assert "work_in_project" not in settings
        # 启动 AppState 不再创建 .zgent/workspace
        assert not (tmp_path / ".zgent" / "workspace").exists()
    finally:
        server.shutdown()
        server.server_close()


def test_settings_api_no_longer_persists_work_in_project(tmp_path: Path):
    server, base = _start(tmp_path)
    try:
        saved = _post_json(base, "/api/settings", {
            "provider": "mock",
            "work_in_project": True,
        })
        assert "work_in_project" not in saved
        stored = json.loads((tmp_path / ".zgent" / "settings.json").read_text(encoding="utf-8"))
        assert "work_in_project" not in stored
    finally:
        server.shutdown()
        server.server_close()
