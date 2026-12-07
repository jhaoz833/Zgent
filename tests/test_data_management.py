"""数据与日志统计：只读统计、带确认的清理，以及不能越界的边界。"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from zgent.config import Config
from zgent.server import ZgentServer
from zgent.types import Message


def _start(tmp_path: Path) -> tuple[ZgentServer, str]:
    config = Config(workspace=tmp_path, provider="mock", app_dir=tmp_path / "app")
    server = ZgentServer(("127.0.0.1", 0), config)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def _get_json(base: str, path: str) -> dict:
    with urlopen(base + path, timeout=20) as response:
        return json.loads(response.read())


def _post_json(base: str, path: str, payload: dict) -> tuple[int, dict]:
    request = Request(
        base + path,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=20) as response:
            return response.status, json.loads(response.read())
    except HTTPError as exc:
        return exc.code, json.loads(exc.read())


def _seed_data(tmp_path: Path) -> None:
    state_dir = tmp_path / ".zgent"
    sessions = state_dir / "sessions"
    sessions.mkdir(parents=True, exist_ok=True)
    (sessions / "s1.json").write_text('{"id": "s1"}', encoding="utf-8")
    (sessions / "s1.title").write_text("第一次对话", encoding="utf-8")
    memory = state_dir / "memory"
    memory.mkdir(parents=True, exist_ok=True)
    (memory / "e1.jsonl").write_text("x" * 10, encoding="utf-8")
    workspace = state_dir / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    (workspace / "out.txt").write_text("y" * 20, encoding="utf-8")
    tasks = state_dir / "tasks"
    tasks.mkdir(parents=True, exist_ok=True)
    (tasks / "t1.json").write_text("{}", encoding="utf-8")
    # settings.json 绝不能被清理动到
    (state_dir / "settings.json").write_text(json.dumps({"model": "keep-me"}), encoding="utf-8")
    # 项目源码同样不能被清理动到
    (tmp_path / "code.txt").write_text("source", encoding="utf-8")


def test_data_stats_counts_files(tmp_path: Path):
    server, base = _start(tmp_path)
    try:
        _seed_data(tmp_path)
        data = _get_json(base, "/api/data/stats")
        sessions_bytes = len('{"id": "s1"}'.encode("utf-8")) + len("第一次对话".encode("utf-8"))
        assert data["sessions"] == {"count": 2, "bytes": sessions_bytes}
        assert data["memory"] == {"count": 1, "bytes": 10}
        assert data["workspace"] == {"count": 1, "bytes": 20}
        assert data["tasks"] == {"count": 1, "bytes": 2}
        assert data["logs"]["path"].endswith("zgent.log")
    finally:
        server.shutdown()


def test_data_clean_requires_confirm(tmp_path: Path):
    server, base = _start(tmp_path)
    try:
        _seed_data(tmp_path)
        status, _ = _post_json(base, "/api/data/clean", {"targets": ["sessions"]})
        assert status == 400
        status, _ = _post_json(base, "/api/data/clean", {"targets": ["sessions"], "confirm": False})
        assert status == 400
        status, _ = _post_json(base, "/api/data/clean", {"targets": [], "confirm": True})
        assert status == 400
        # 数据都还在
        assert (tmp_path / ".zgent" / "sessions" / "s1.json").exists()
    finally:
        server.shutdown()


def test_data_clean_rejects_unknown_targets(tmp_path: Path):
    server, base = _start(tmp_path)
    try:
        _seed_data(tmp_path)
        for targets in (["settings"], ["logs"], ["sessions", "../secrets"], ["sessions/.."]):
            status, data = _post_json(base, "/api/data/clean", {"targets": targets, "confirm": True})
            assert status == 400, targets
            assert data["error"]
        # settings.json 与数据都完好
        assert (tmp_path / ".zgent" / "settings.json").exists()
        assert (tmp_path / ".zgent" / "sessions" / "s1.json").exists()
    finally:
        server.shutdown()


def test_data_clean_sessions_clears_runtime_cache(tmp_path: Path):
    server, base = _start(tmp_path)
    try:
        state = server.projects.state()
        session = state.session(None)
        session.append(Message(role="user", content="这条消息应该被清理掉"))

        status, _ = _post_json(base, "/api/data/clean", {
            "targets": ["sessions"], "confirm": True,
        })
        assert status == 200
        assert state.sessions == {}
        assert state.todos == {}

        bootstrap = _get_json(base, "/api/bootstrap")
        assert bootstrap["messages"] == []
    finally:
        server.shutdown()


def test_data_clean_removes_targets(tmp_path: Path):
    server, base = _start(tmp_path)
    try:
        _seed_data(tmp_path)
        status, data = _post_json(base, "/api/data/clean", {
            "targets": ["sessions", "memory", "workspace", "tasks"],
            "confirm": True,
        })
        assert status == 200
        assert data["cleaned"] == ["sessions", "memory", "workspace", "tasks"]
        state_dir = tmp_path / ".zgent"
        # *.title 随会话目录一起删掉
        assert not (state_dir / "sessions" / "s1.json").exists()
        assert not (state_dir / "sessions" / "s1.title").exists()
        assert not (state_dir / "memory" / "e1.jsonl").exists()
        assert not (state_dir / "workspace" / "out.txt").exists()
        assert not (state_dir / "tasks" / "t1.json").exists()
        # settings.json 与项目源码没被动
        settings = json.loads((state_dir / "settings.json").read_text(encoding="utf-8"))
        assert settings["model"] == "keep-me"
        assert (tmp_path / "code.txt").exists()
        # 统计归零，目录重建为空
        stats = _get_json(base, "/api/data/stats")
        assert stats["sessions"]["count"] == 0
        assert stats["memory"]["count"] == 0
        assert stats["workspace"]["count"] == 0
        assert stats["tasks"]["count"] == 0
    finally:
        server.shutdown()