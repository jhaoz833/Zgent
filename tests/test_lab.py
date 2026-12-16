"""Z·LAB 灵感实验室：灵感账本落盘、原型扫描、HTTP 接口与主界面接线。"""

from __future__ import annotations

import json
import shutil
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from zgent import lab
from zgent.config import Config
from zgent.server import ZgentServer
from zgent.skills import load_skills

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "zgent" / "web"


def _start(tmp_path: Path, auto_add: bool = True) -> tuple[ZgentServer, str]:
    config = Config(workspace=tmp_path, provider="mock", app_dir=tmp_path / "app")
    server = ZgentServer(("127.0.0.1", 0), config, auto_add_workspace=auto_add)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def _request(base: str, path: str, method: str = "GET", payload: dict | None = None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    request = Request(base + path, data=data, headers=headers, method=method)
    try:
        with urlopen(request, timeout=20) as response:
            body = response.read()
            content_type = response.headers.get("Content-Type", "")
            return response.status, json.loads(body) if "json" in content_type else body
    except HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


def test_inspiration_store_roundtrip_and_limits(tmp_path: Path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    assert lab.load_inspirations(workspace) == []

    with pytest.raises(ValueError):
        lab.add_inspiration(workspace, "   ")

    first = lab.add_inspiration(workspace, "  做一个会下雨的小岛\n\n\n\n雨滴变成星星  ", source="meteor", module="流星许愿")
    assert first["source"] == "meteor"
    assert first["module"] == "流星许愿"
    assert first["text"] == "做一个会下雨的小岛\n\n雨滴变成星星"
    assert len(first["id"]) == 10 and first["at"]

    second = lab.add_inspiration(workspace, "长" * 900, source="unknown-source", module="m" * 50, meta={"planet": "烛龙", "n": 3, "bad": {"x": 1}})
    assert second["source"] == "note"
    assert len(second["text"]) == lab.MAX_TEXT
    assert len(second["module"]) == lab.MAX_MODULE
    assert second["meta"] == {"planet": "烛龙", "n": 3}

    items = lab.load_inspirations(workspace)
    assert [item["id"] for item in items] == [second["id"], first["id"]]

    stored = json.loads((workspace / ".zgent" / "lab" / "inspirations.json").read_text(encoding="utf-8"))
    assert stored["version"] == 1 and len(stored["inspirations"]) == 2

    assert lab.delete_inspiration(workspace, first["id"]) is True
    assert lab.delete_inspiration(workspace, first["id"]) is False
    assert [item["id"] for item in lab.load_inspirations(workspace)] == [second["id"]]


def test_prototype_scan_reads_title_and_description(tmp_path: Path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    assert lab.list_prototypes(workspace) == []

    folder = workspace / "lab"
    folder.mkdir()
    (folder / "ember-palette.html").write_text(
        '<!doctype html><html><head><title>余烬配色 &amp; 星轨</title>'
        '<meta name="description" content="拖拽调出一套从深夜烧到天亮的配色。"></head><body></body></html>',
        encoding="utf-8",
    )
    (folder / "tide.html").write_text(
        "<html><head><meta content='十秒潮汐，只用光。' name='description'></head><body></body></html>",
        encoding="utf-8",
    )
    (folder / "hidden.html").write_text("<title>忽略</title>", encoding="utf-8")
    (folder / "notes.txt").write_text("not a prototype", encoding="utf-8")
    (folder / "nested").mkdir()
    (folder / "nested" / "deep.html").write_text("<title>不扫描子目录</title>", encoding="utf-8")

    rows = {row["name"]: row for row in lab.list_prototypes(workspace)}
    assert set(rows) == {"ember-palette.html", "tide.html", "hidden.html"}
    assert rows["ember-palette.html"]["title"] == "余烬配色 & 星轨"
    assert rows["ember-palette.html"]["desc"] == "拖拽调出一套从深夜烧到天亮的配色。"
    assert rows["ember-palette.html"]["path"] == "lab/ember-palette.html"
    assert rows["tide.html"]["title"] == "tide"
    assert rows["tide.html"]["desc"] == "十秒潮汐，只用光。"


def test_state_payload_without_workspace():
    payload = lab.state_payload(SimpleNamespace(project=None, config=None))
    assert payload == {"needs_workspace": True, "workspace": None, "inspirations": [], "prototypes": []}


def test_lab_http_flow(tmp_path: Path):
    (tmp_path / "lab").mkdir()
    (tmp_path / "lab" / "demo.html").write_text(
        "<title>演示原型</title><meta name='description' content='点一下就会发光。'><canvas></canvas>",
        encoding="utf-8",
    )
    server, base = _start(tmp_path)
    try:
        for route in ("/lab", "/lab/", "/lab.css", "/lab.js", "/lab-galaxy.js"):
            status, body = _request(base, route)
            assert status == 200, route
        status, body = _request(base, "/lab")
        assert "灵感实验室" in body.decode("utf-8")

        status, data = _request(base, "/api/lab/state")
        assert status == 200
        assert data["needs_workspace"] is False
        assert data["workspace"]["path"] == str(tmp_path)
        assert data["inspirations"] == []
        assert [row["name"] for row in data["prototypes"]] == ["demo.html"]

        # 原型内容沿用工作区文件接口读取，供试玩器塞进沙箱 iframe
        status, file_data = _request(base, "/api/file?path=lab%2Fdemo.html")
        assert status == 200 and "演示原型" in file_data["content"]

        status, data = _request(
            base,
            "/api/lab/inspirations",
            method="POST",
            payload={"text": "坐一趟只在夜里开的列车", "source": "galaxy", "module": "银河漫游", "meta": {"planet": "烛龙"}},
        )
        assert status == 200
        record = data["inspiration"]
        assert record["source"] == "galaxy" and record["meta"] == {"planet": "烛龙"}
        assert len(data["inspirations"]) == 1
        on_disk = json.loads((tmp_path / ".zgent" / "lab" / "inspirations.json").read_text(encoding="utf-8"))
        assert on_disk["inspirations"][0]["text"] == "坐一趟只在夜里开的列车"

        status, data = _request(base, "/api/lab/inspirations", method="POST", payload={"text": "   "})
        assert status == 400

        status, data = _request(base, f"/api/lab/inspirations/{record['id']}", method="DELETE")
        assert status == 200 and data["deleted"] == record["id"] and data["inspirations"] == []
        status, _ = _request(base, f"/api/lab/inspirations/{record['id']}", method="DELETE")
        assert status == 404
    finally:
        server.shutdown()
        server.server_close()


def test_lab_without_workspace_stays_playable(tmp_path: Path):
    server, base = _start(tmp_path, auto_add=False)
    try:
        status, body = _request(base, "/lab")
        assert status == 200 and "灵感实验室" in body.decode("utf-8")
        status, data = _request(base, "/api/lab/state")
        assert status == 200 and data["needs_workspace"] is True and data["inspirations"] == []
        status, data = _request(base, "/api/lab/inspirations", method="POST", payload={"text": "没有工作区"})
        assert status == 409
    finally:
        server.shutdown()
        server.server_close()


def test_main_ui_links_lab_and_consumes_handoff():
    index = (WEB / "index.html").read_text(encoding="utf-8")
    assert 'id="labNav"' in index and 'href="/lab"' in index
    boot = (WEB / "app-boot.js").read_text(encoding="utf-8")
    assert "function applyLabHandoff" in boot
    assert "zgent.lab.handoff" in boot
    assert "applyLabHandoff(data.skills || [])" in boot
    sw = (WEB / "sw.js").read_text(encoding="utf-8")
    for asset in ('"/lab"', '"/lab.css"', '"/lab.js"', '"/lab-galaxy.js"'):
        assert asset in sw, f"sw.js SHELL 缺少 {asset}"


def test_creative_lab_skill_is_discoverable():
    skills = load_skills(ROOT / "skills")
    assert "creative-lab" in skills
    skill = skills["creative-lab"]
    assert skill.description and "lab/" in skill.body
    assert "<title>" in skill.body and "零外部依赖" in skill.body


@pytest.mark.skipif(shutil.which("node") is None, reason="没装 node，跳过 JS 语法检查")
def test_lab_scripts_parse():
    for name in ("lab.js", "lab-galaxy.js"):
        result = subprocess.run(["node", "--check", str(WEB / name)], capture_output=True, text=True)
        assert result.returncode == 0, f"{name} 语法错误：{result.stderr}"
