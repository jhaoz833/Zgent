"""项目生命周期：创建、改名、重定位、清理运行时数据的行为约定。"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

import pytest

from zgent.config import Config
from zgent.memory.session import Session
from zgent.projects import ProjectRegistry, project_id_for
from zgent.server import ZgentServer
from zgent.types import Message


def _registry(tmp_path: Path) -> ProjectRegistry:
    return ProjectRegistry.load(tmp_path / "app")


def test_registry_create_project_creates_dir_and_state(tmp_path: Path):
    parent = tmp_path / "work"
    parent.mkdir()
    registry = _registry(tmp_path)

    project = registry.create(parent, "demo")

    target = parent / "demo"
    assert project.path == str(target)
    assert project.id == project_id_for(target)
    assert target.is_dir()
    assert (target / ".zgent").is_dir()

    # 落盘后重新加载，项目仍在注册表里
    registry.save()
    reloaded = ProjectRegistry.load(tmp_path / "app")
    assert reloaded.get(project.id) is not None

    # 空名称被拒绝
    with pytest.raises(ValueError, match="项目名称不能为空"):
        registry.create(parent, "   ")


def test_registry_create_rejects_non_empty_target(tmp_path: Path):
    parent = tmp_path / "work"
    parent.mkdir()
    occupied = parent / "demo"
    occupied.mkdir()
    (occupied / "existing.txt").write_text("x", encoding="utf-8")
    registry = _registry(tmp_path)

    with pytest.raises(ValueError, match="目录已存在且非空"):
        registry.create(parent, "demo")

    # 已存在的空目录允许直接使用
    empty = parent / "empty"
    empty.mkdir()
    project = registry.create(parent, "empty")
    assert project.path == str(empty)
    assert (empty / ".zgent").is_dir()


def test_registry_rename_persists_after_reload(tmp_path: Path):
    parent = tmp_path / "work"
    parent.mkdir()
    registry = _registry(tmp_path)
    project = registry.create(parent, "demo")

    renamed = registry.rename(project.id, "新名字")
    assert renamed is not None
    assert renamed.name == "新名字"
    # 只改显示名：路径与 id 不变
    assert renamed.path == project.path
    assert renamed.id == project.id

    registry.save()
    reloaded = ProjectRegistry.load(tmp_path / "app")
    assert reloaded.get(project.id).name == "新名字"

    # 不存在的项目返回 None
    assert registry.rename("no-such-id", "x") is None


def test_registry_relocate_moves_state_and_updates_id(tmp_path: Path):
    parent = tmp_path / "work"
    parent.mkdir()
    registry = _registry(tmp_path)
    project = registry.create(parent, "demo")

    old_state = Path(project.path) / ".zgent"
    (old_state / "sessions").mkdir()
    (old_state / "sessions" / "s.jsonl").write_text("{}\n", encoding="utf-8")
    registry.set_active(project.id)

    new_parent = tmp_path / "new-work"
    new_parent.mkdir()
    new_path = new_parent / "demo"
    new_path.mkdir()
    old_id = project.id
    moved = registry.relocate(old_id, new_path)

    assert moved.id == project_id_for(new_path)
    assert moved.path == str(new_path)
    # active 指向的 id 同步更新
    assert registry.active_id == moved.id
    # .zgent 已迁移到新位置
    assert (new_path / ".zgent" / "sessions" / "s.jsonl").is_file()

    registry.save()
    reloaded = ProjectRegistry.load(tmp_path / "app")
    assert reloaded.get(moved.id) is not None
    # 旧 id 不再存在于注册表（relocate 原地改 id，需先记下旧值）
    assert reloaded.get(old_id) is None

    # 被其他项目占用的路径被拒绝
    other = registry.create(new_parent, "other")
    with pytest.raises(ValueError, match="已经被其他项目占用"):
        registry.relocate(moved.id, Path(other.path))

    # 不存在的项目抛 KeyError；新路径不是目录抛 NotADirectoryError
    with pytest.raises(KeyError):
        registry.relocate("no-such-id", new_path)
    with pytest.raises(NotADirectoryError):
        registry.relocate(moved.id, tmp_path / "missing-dir")


def test_registry_purge_removes_only_zgent(tmp_path: Path):
    parent = tmp_path / "work"
    parent.mkdir()
    registry = _registry(tmp_path)
    project = registry.create(parent, "demo")
    source = Path(project.path) / "main.py"
    source.write_text("print(1)\n", encoding="utf-8")

    assert registry.purge_state(project.id) is True
    assert not (Path(project.path) / ".zgent").exists()
    # 项目源码不动，注册表也不动
    assert source.is_file()
    assert registry.get(project.id) is not None

    # 不存在的项目返回 False
    assert registry.purge_state("no-such-id") is False


# --------------------------------------------------------------------- API


def test_api_choose_directory_returns_selected_path(monkeypatch, tmp_path: Path):
    monkeypatch.setattr("zgent.server._choose_folder_dialog", lambda title="": str(tmp_path))
    server, base = _start(tmp_path)
    try:
        data = _post_json(base, "/api/dialog/directory", {})
        assert data["path"] == str(tmp_path)
        assert data["cancelled"] is False
    finally:
        server.shutdown()
        server.server_close()


def test_api_choose_directory_treats_empty_as_cancel(monkeypatch, tmp_path: Path):
    monkeypatch.setattr("zgent.server._choose_folder_dialog", lambda title="": "")
    server, base = _start(tmp_path)
    try:
        data = _post_json(base, "/api/dialog/directory", {})
        assert data["path"] == ""
        assert data["cancelled"] is True
    finally:
        server.shutdown()
        server.server_close()


def _start(tmp_path: Path) -> tuple[ZgentServer, str]:
    config = Config(workspace=tmp_path, provider="mock")
    server = ZgentServer(("127.0.0.1", 0), config)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def _start_no_auto(tmp_path: Path) -> tuple[ZgentServer, str]:
    config = Config(workspace=tmp_path, provider="mock", app_dir=tmp_path / "app")
    server = ZgentServer(("127.0.0.1", 0), config, auto_add_workspace=False)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def _get_json(base: str, path: str) -> dict:
    with urlopen(base + path, timeout=20) as response:
        return json.loads(response.read())


def _post_json(base: str, path: str, payload: dict) -> dict:
    request = Request(
        base + path,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=20) as response:
        return json.loads(response.read())


def _patch_json(base: str, path: str, payload: dict) -> dict:
    request = Request(
        base + path,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="PATCH",
    )
    with urlopen(request, timeout=20) as response:
        return json.loads(response.read())


def _delete(base: str, path: str) -> dict:
    request = Request(base + path, method="DELETE")
    with urlopen(request, timeout=20) as response:
        return json.loads(response.read())


def test_api_create_project_creates_directory(tmp_path: Path):
    server, base = _start(tmp_path)
    try:
        # 当前项目带着 settings.json：新建项目应当继承一份
        startup_settings = tmp_path / ".zgent" / "settings.json"
        startup_settings.parent.mkdir(parents=True, exist_ok=True)
        startup_settings.write_text(json.dumps({"model": "demo-model"}), encoding="utf-8")

        parent = tmp_path / "work"
        parent.mkdir()
        added = _post_json(base, "/api/projects", {
            "mode": "create", "parent": str(parent), "name": "demo",
        })
        project = added["project"]
        target = parent / "demo"
        assert project["name"] == "demo"
        assert project["path"] == str(target)
        assert target.is_dir()
        assert (target / ".zgent").is_dir()
        assert (target / ".zgent" / "settings.json").exists()
        # 新项目进入清单，启动目录仍是第一个项目
        assert len(added["projects"]) == 2
        assert any(row["id"] == project["id"] for row in added["projects"])
    finally:
        server.shutdown()
        server.server_close()


def test_api_create_rejects_non_empty_target(tmp_path: Path):
    server, base = _start(tmp_path)
    try:
        parent = tmp_path / "work"
        parent.mkdir()
        occupied = parent / "demo"
        occupied.mkdir()
        (occupied / "existing.txt").write_text("x", encoding="utf-8")
        request = Request(
            base + "/api/projects",
            data=json.dumps({"mode": "create", "parent": str(parent), "name": "demo"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(HTTPError) as excinfo:
            urlopen(request, timeout=20)
        assert excinfo.value.code == 400
        assert "目录已存在且非空" in json.loads(excinfo.value.read())["error"]
    finally:
        server.shutdown()
        server.server_close()


def test_api_rename_project(tmp_path: Path):
    server, base = _start(tmp_path)
    try:
        parent = tmp_path / "work"
        parent.mkdir()
        added = _post_json(base, "/api/projects", {
            "mode": "create", "parent": str(parent), "name": "demo",
        })
        new_id = added["project"]["id"]

        patched = _patch_json(base, f"/api/projects/{new_id}", {"name": "新名字"})
        assert patched["project"]["id"] == new_id
        assert patched["project"]["name"] == "新名字"
        assert patched["project"]["path"] == added["project"]["path"]

        listing = _get_json(base, "/api/projects")
        row = next(row for row in listing["projects"] if row["id"] == new_id)
        assert row["name"] == "新名字"

        # 两个字段都为空：400
        empty_request = Request(
            base + f"/api/projects/{new_id}",
            data=json.dumps({}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="PATCH",
        )
        with pytest.raises(HTTPError) as excinfo:
            urlopen(empty_request, timeout=20)
        assert excinfo.value.code == 400

        # 项目不存在：404
        missing_request = Request(
            base + "/api/projects/000000000000",
            data=json.dumps({"name": "x"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="PATCH",
        )
        with pytest.raises(HTTPError) as excinfo:
            urlopen(missing_request, timeout=20)
        assert excinfo.value.code == 404
    finally:
        server.shutdown()
        server.server_close()


def test_api_relocate_project(tmp_path: Path):
    server, base = _start(tmp_path)
    try:
        parent = tmp_path / "work"
        parent.mkdir()
        added = _post_json(base, "/api/projects", {
            "mode": "create", "parent": str(parent), "name": "demo",
        })
        old_id = added["project"]["id"]
        old_path = Path(added["project"]["path"])
        # 旧项目带一点运行时数据：重定位时要跟着复制过去
        (old_path / ".zgent" / "marker.txt").write_text("keep", encoding="utf-8")

        new_parent = tmp_path / "moved"
        new_parent.mkdir()
        new_path = new_parent / "demo"
        new_path.mkdir()
        patched = _patch_json(base, f"/api/projects/{old_id}", {"path": str(new_path)})
        new_id = patched["project"]["id"]
        assert new_id != old_id
        assert patched["project"]["path"] == str(new_path)
        assert (new_path / ".zgent" / "marker.txt").is_file()

        listing = _get_json(base, "/api/projects")
        assert all(row["id"] != old_id for row in listing["projects"])
        assert any(row["id"] == new_id for row in listing["projects"])

        # 新路径不存在：400
        missing_request = Request(
            base + f"/api/projects/{new_id}",
            data=json.dumps({"path": str(tmp_path / "nowhere")}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="PATCH",
        )
        with pytest.raises(HTTPError) as excinfo:
            urlopen(missing_request, timeout=20)
        assert excinfo.value.code == 400
    finally:
        server.shutdown()
        server.server_close()


def test_api_delete_without_purge_keeps_state(tmp_path: Path):
    server, base = _start(tmp_path)
    try:
        parent = tmp_path / "work"
        parent.mkdir()
        added = _post_json(base, "/api/projects", {
            "mode": "create", "parent": str(parent), "name": "demo",
        })
        new_id = added["project"]["id"]
        target = parent / "demo"
        (target / "main.py").write_text("print(1)\n", encoding="utf-8")
        assert (target / ".zgent").is_dir()

        removed = _delete(base, f"/api/projects/{new_id}")
        assert removed["removed"] == new_id
        assert removed["purged"] is False
        assert all(row["id"] != new_id for row in removed["projects"])
        # 注册表移除了，项目文件和 .zgent 都还在
        assert target.is_dir()
        assert (target / "main.py").is_file()
        assert (target / ".zgent").is_dir()
    finally:
        server.shutdown()
        server.server_close()


def test_api_delete_with_purge_removes_only_zgent(tmp_path: Path):
    server, base = _start(tmp_path)
    try:
        parent = tmp_path / "work"
        parent.mkdir()
        added = _post_json(base, "/api/projects", {
            "mode": "create", "parent": str(parent), "name": "demo",
        })
        new_id = added["project"]["id"]
        target = parent / "demo"
        (target / "main.py").write_text("print(1)\n", encoding="utf-8")
        assert (target / ".zgent").is_dir()
        # 激活后再清理：验证运行时状态缓存也被同步清掉
        _post_json(base, "/api/projects/activate", {"id": new_id})
        assert server.projects._states.get(new_id) is not None

        removed = _delete(base, f"/api/projects/{new_id}?purge=1")
        assert removed["removed"] == new_id
        assert removed["purged"] is True
        assert all(row["id"] != new_id for row in removed["projects"])
        # 只删 .zgent：源码保留，项目目录保留
        assert target.is_dir()
        assert (target / "main.py").is_file()
        assert not (target / ".zgent").exists()
        # 注册表必须落盘，重启后不能复活；运行时缓存也必须清掉
        reloaded = ProjectRegistry.load(tmp_path / ".zgent")
        assert reloaded.get(new_id) is None
        assert server.projects._states.get(new_id) is None
    finally:
        server.shutdown()
        server.server_close()


def test_fresh_server_requires_workspace_selection(tmp_path: Path):
    """DSH 式冷启动：没有工作区时 bootstrap 返回 needs_workspace，不自动登记启动目录。"""
    server, base = _start_no_auto(tmp_path)
    try:
        bootstrap = _get_json(base, "/api/bootstrap")
        assert bootstrap["needs_workspace"] is True
        assert bootstrap["project"] == {}
        assert bootstrap["session"] == ""
        assert bootstrap["messages"] == []
        assert bootstrap["work_root"] == ""

        settings = _get_json(base, "/api/settings")
        assert settings["needs_workspace"] is True
        assert settings["workspace"] == ""

        stats = _get_json(base, "/api/data/stats")
        assert stats["sessions"]["count"] == 0
        assert stats["memory"]["count"] == 0
        files = _get_json(base, "/api/files")
        assert files["entries"] == []
        assert files["truncated"] is False
        assert _get_json(base, "/api/sessions")["sessions"] == []
        assert _get_json(base, "/api/tools")["tools"] == []

        workspace = tmp_path / "chosen"
        workspace.mkdir()
        added = _post_json(base, "/api/projects", {
            "mode": "attach",
            "path": str(workspace),
        })
        workspace_id = added["project"]["id"]
        _post_json(base, "/api/projects/activate", {"id": workspace_id})

        bootstrap = _get_json(base, "/api/bootstrap")
        assert bootstrap["needs_workspace"] is False
        assert bootstrap["project"]["id"] == workspace_id
        assert Path(bootstrap["work_root"]).resolve() == workspace.resolve()
        # 文件夹名自动成为工作区显示名，不需要用户另外输入项目名
        assert bootstrap["project"]["name"] == "chosen"
    finally:
        server.shutdown()
        server.server_close()


# ------------------------------------------- 内置目录浏览器（不依赖系统对话框）


def test_api_list_directories(tmp_path: Path):
    server, base = _start_no_auto(tmp_path)
    try:
        root = tmp_path / "browse"
        (root / "beta").mkdir(parents=True)
        (root / "Alpha").mkdir()
        (root / "note.txt").write_text("x", encoding="utf-8")

        data = _get_json(base, "/api/fs/dirs?path=" + quote(str(root)))
        assert Path(data["path"]) == root.resolve()
        assert [row["name"] for row in data["entries"]] == ["Alpha", "beta"]
        assert data["parent"] == str(root.resolve().parent)
        assert data["truncated"] is False

        # 空 path：返回盘符/根与主目录，供选择器做快捷入口
        roots = _get_json(base, "/api/fs/dirs")
        assert roots["roots"]
        assert roots["home"] == str(Path.home())

        # 不存在 / 不是目录：明确区分，不再把两者混成一句“目录不存在”
        with pytest.raises(HTTPError) as excinfo:
            _get_json(base, "/api/fs/dirs?path=" + quote(str(tmp_path / "missing")))
        assert excinfo.value.code == 404
        assert json.loads(excinfo.value.read())["code"] == "not_found"

        with pytest.raises(HTTPError) as excinfo:
            _get_json(base, "/api/fs/dirs?path=" + quote(str(root / "note.txt")))
        assert excinfo.value.code == 400
        assert json.loads(excinfo.value.read())["code"] == "not_dir"
    finally:
        server.shutdown()
        server.server_close()


def test_api_attach_accepts_quoted_and_env_paths(tmp_path: Path, monkeypatch):
    """用户从资源管理器复制的路径常带引号，也常写 %USERPROFILE% 这类变量。"""
    server, base = _start_no_auto(tmp_path)
    try:
        workspace = tmp_path / "quoted"
        workspace.mkdir()
        added = _post_json(base, "/api/projects", {
            "mode": "attach",
            "path": f'"{workspace}"',
        })
        assert added["project"]["path"] == str(workspace.resolve())
        assert added["project"]["name"] == "quoted"

        env_dir = tmp_path / "from-env"
        env_dir.mkdir()
        monkeypatch.setenv("ZGENT_TEST_WORKSPACE", str(env_dir))
        raw = "%ZGENT_TEST_WORKSPACE%" if os.name == "nt" else "$ZGENT_TEST_WORKSPACE"
        added = _post_json(base, "/api/projects", {"mode": "attach", "path": raw})
        assert added["project"]["path"] == str(env_dir.resolve())
    finally:
        server.shutdown()
        server.server_close()


def test_registry_save_leaves_no_temp_file(tmp_path: Path):
    parent = tmp_path / "work"
    parent.mkdir()
    registry = _registry(tmp_path)
    registry.create(parent, "demo")
    registry.save()
    assert registry.path.is_file()
    assert not (registry.path.parent / (registry.path.name + ".tmp")).exists()
    assert ProjectRegistry.load(tmp_path / "app").projects


def test_api_session_groups_by_workspace(tmp_path: Path):
    """左栏按工作区嵌套会话：/api/sessions/all 每个工作区带自己的会话。"""
    server, base = _start_no_auto(tmp_path)
    try:
        alpha = tmp_path / "alpha"
        beta = tmp_path / "beta"
        alpha.mkdir()
        beta.mkdir()
        alpha_project = _post_json(base, "/api/projects", {
            "mode": "attach", "path": str(alpha),
        })["project"]
        beta_project = _post_json(base, "/api/projects", {
            "mode": "attach", "path": str(beta),
        })["project"]

        for project, title in ((alpha_project, "Alpha 会话"), (beta_project, "Beta 会话")):
            session = Session.new(Path(project["path"]) / ".zgent" / "sessions")
            session.append(Message(role="user", content=title))

        groups = _get_json(base, "/api/sessions/all")["groups"]
        by_id = {row["id"]: row for row in groups}
        assert [item["title"] for item in by_id[alpha_project["id"]]["sessions"]] == ["Alpha 会话"]
        assert [item["title"] for item in by_id[beta_project["id"]]["sessions"]] == ["Beta 会话"]
        # 每个分组都带路径、缺失标记与活动标记，前端可直接渲染
        assert by_id[beta_project["id"]]["path"] == str(beta.resolve())
        assert by_id[beta_project["id"]]["missing"] is False
        assert sum(1 for row in groups if row["active"]) == 1
    finally:
        server.shutdown()
        server.server_close()