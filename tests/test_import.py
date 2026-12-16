"""浮岛导入（community plays）：链接解析、拉取复检、落盘 lab/、改编来源与 HTTP 接口。"""

from __future__ import annotations

import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from zgent import community, lab, plays
from zgent.config import Config
from zgent.server import ZgentServer
from zgent.skills import load_skills

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "zgent" / "web"

GOOD_HTML = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>雨岛 · 会变成星星的雨</title>
<meta name="description" content="点一下雨滴，它会停在半空变成星星。">
</head><body style="background:#0b1026"><canvas id="c"></canvas><script>
document.getElementById('c').addEventListener('pointerdown', () => {});
</script></body></html>
"""


class FakeFudao:
    """本地假浮岛静态站：/data/community_plays.json + community_plays_assets.json。"""

    def __init__(self) -> None:
        self.assets: dict[str, str] = {"rain-island": GOOD_HTML}
        self.sha_override: str | None = None
        self.plays: list[dict] = [self._meta("rain-island", GOOD_HTML)]
        site = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                if self.path == "/data/community_plays.json":
                    body = json.dumps({"schema": "fudao.plays/1", "plays": site.plays}, ensure_ascii=False).encode("utf-8")
                elif self.path == "/data/community_plays_assets.json":
                    body = json.dumps(site.assets, ensure_ascii=False).encode("utf-8")
                else:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @staticmethod
    def _meta(slug: str, html: str) -> dict:
        raw = html.encode("utf-8")
        checks = plays.analyze_html(html, len(raw))
        return {
            "slug": slug,
            "title": "雨岛 · 会变成星星的雨",
            "summary": "点一下雨滴，它会停在半空变成星星。",
            "author": {"github": "jhaoz833", "display": "岛主"},
            "tags": ["雨", "星星"],
            "controls": "点雨滴",
            "license": "CC-BY-4.0",
            "palette": ["#0b1026", "#f5d9a0"],
            "remix_of": None,
            "featured": True,
            "verify": {
                "passed": sum(1 for item in checks if item["ok"]),
                "total": len(checks),
                "sha256": hashlib.sha256(raw).hexdigest(),
            },
        }

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture()
def fake_fudao(monkeypatch):
    site = FakeFudao()
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost,::1")
    monkeypatch.setenv("ZGENT_FUDAO_BASE", site.base)
    yield site
    site.close()


def test_extract_slug_accepts_forms_and_rejects_foreign_hosts(monkeypatch):
    monkeypatch.setenv("ZGENT_FUDAO_BASE", "https://jhaoz833.github.io")
    assert community.extract_slug("rain-island") == "rain-island"
    assert community.extract_slug("https://jhaoz833.github.io/lab/plays/rain-island") == "rain-island"
    assert community.extract_slug("https://jhaoz833.github.io/lab/plays/rain-island/?x=1#top") == "rain-island"
    assert community.extract_slug("/lab/plays/ember-palette/") == "ember-palette"
    for bad in ("", "   ", "R", "Bad Slug!", "https://evil.example/lab/plays/rain-island", "https://jhaoz833.github.io/lab/galaxy", "https://jhaoz833.github.io/lab/plays/UPPER"):
        with pytest.raises(community.CommunityError):
            community.extract_slug(bad)


def test_fudao_base_env_validation(monkeypatch):
    monkeypatch.delenv("ZGENT_FUDAO_BASE", raising=False)
    assert community.fudao_base() == "https://jhaoz833.github.io"
    monkeypatch.setenv("ZGENT_FUDAO_BASE", "ftp://x")
    with pytest.raises(community.CommunityError) as err:
        community.fudao_base()
    assert err.value.status == 500


def test_fetch_catalog_trims_fields(fake_fudao):
    catalog = community.fetch_catalog()
    assert len(catalog) == 1
    item = catalog[0]
    assert item["slug"] == "rain-island" and item["featured"] is True
    assert item["author"] == {"github": "jhaoz833", "display": "岛主"}
    assert item["verify"]["total"] == 6 and len(item["verify"]["sha256"]) == 64
    assert "tags" in item and item["palette"] == ["#0b1026", "#f5d9a0"]


def test_import_play_writes_lab_records_origin_and_ledger(tmp_path, fake_fudao):
    ws = tmp_path / "ws"
    ws.mkdir()
    record = community.import_play(ws, "https://jhaoz833.github.io/lab/plays/rain-island")
    assert record["file"] == "lab/rain-island.html"
    assert record["filename"] == "rain-island.html"
    assert record["origin"]["remix_of"] == "rain-island"
    target = ws / "lab" / "rain-island.html"
    assert target.read_text(encoding="utf-8") == GOOD_HTML

    origin = lab.load_imports(ws)["rain-island.html"]
    assert origin["slug"] == "rain-island" and origin["author"] == "jhaoz833"
    assert origin["sha256"] == hashlib.sha256(GOOD_HTML.encode("utf-8")).hexdigest()

    items = lab.load_inspirations(ws)
    assert len(items) == 1 and items[0]["source"] == "fudao" and items[0]["module"] == "岛民作品"
    assert items[0]["meta"]["file"] == "rain-island.html" and items[0]["meta"]["remix_of"] == "rain-island"

    proto = next(row for row in lab.list_prototypes(ws) if row["name"] == "rain-island.html")
    assert proto["origin"] == {"slug": "rain-island", "title": "雨岛 · 会变成星星的雨", "author": "jhaoz833", "remix_of": "rain-island"}

    # 二次导入同一作品：自动换名，不覆盖已改过的文件
    target.write_text(target.read_text(encoding="utf-8").replace("星星", "月亮"), encoding="utf-8")
    again = community.import_play(ws, "rain-island")
    assert again["file"] == "lab/rain-island-remix.html"
    assert "星星" in (ws / "lab" / "rain-island-remix.html").read_text(encoding="utf-8")
    assert len(lab.load_inspirations(ws)) == 2


def test_import_rejects_tampered_invalid_and_unknown(tmp_path, fake_fudao):
    ws = tmp_path / "ws"
    ws.mkdir()
    # 哈希不一致
    tampered = fake_fudao.assets["rain-island"].replace("星星", "方糖")
    fake_fudao.assets["rain-island"] = tampered
    with pytest.raises(community.CommunityError) as err:
        community.import_play(ws, "rain-island")
    assert "哈希" in str(err.value) and err.value.status == 400
    assert not (ws / "lab" / "rain-island.html").exists()

    # 清单里的 sha 与 HTML 同步后但 HTML 不过校验（有外链）
    leaky = GOOD_HTML.replace("</body>", '<img src="https://pic.example/a.png"></body>')
    fake_fudao.assets["rain-island"] = leaky
    fake_fudao.plays = [FakeFudao._meta("rain-island", leaky)]
    with pytest.raises(community.CommunityError) as err:
        community.import_play(ws, "rain-island")
    assert "上岛校验" in str(err.value)

    # 不存在的作品
    with pytest.raises(community.CommunityError) as err:
        community.import_play(ws, "no-such-play")
    assert err.value.status == 404


def test_remix_metadata_flows_into_export_draft_and_manifest(tmp_path, fake_fudao):
    ws = tmp_path / "ws"
    ws.mkdir()
    community.import_play(ws, "rain-island")
    draft = plays.draft_payload(ws, "lab/rain-island.html")
    assert draft["remix_of"] == "rain-island"
    assert draft["origin"]["slug"] == "rain-island" and draft["origin"]["author"] == "jhaoz833"

    fields = {"slug": "rain-island", "summary": "点雨滴变星星", "title": "雨岛", "tags": "雨"}
    manifest, _, _ = plays.export_bundle(ws, "lab/rain-island.html", fields)
    # 没显式传 remix_of 时沿用导入来源
    assert manifest["remix_of"] == "rain-island"
    manifest2, _, _ = plays.export_bundle(ws, "lab/rain-island.html", {**fields, "remix_of": ""})
    assert manifest2["remix_of"] is None
    manifest3, _, _ = plays.export_bundle(ws, "lab/rain-island.html", {**fields, "remix_of": "ember-palette"})
    assert manifest3["remix_of"] == "ember-palette"
    with pytest.raises(plays.PlayError):
        plays.export_bundle(ws, "lab/rain-island.html", {**fields, "remix_of": "坏 slug"})


def _start_server(tmp_path: Path, workspace: Path, auto_add: bool = True) -> tuple[ZgentServer, str]:
    config = Config(workspace=workspace, provider="mock", app_dir=tmp_path / "app")
    server = ZgentServer(("127.0.0.1", 0), config, auto_add_workspace=auto_add)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def _request(base: str, path: str, method: str = "GET", payload: dict | None = None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    request = Request(base + path, data=data, headers=headers, method=method)
    try:
        with urlopen(request, timeout=20) as response:
            return response.status, json.loads(response.read())
    except HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


def test_http_community_and_import_flow(tmp_path, fake_fudao):
    ws = tmp_path / "ws"
    ws.mkdir()
    server, base = _start_server(tmp_path, ws)
    try:
        status, data = _request(base, "/api/lab/community")
        assert status == 200 and data["base"] == fake_fudao.base
        assert [item["slug"] for item in data["plays"]] == ["rain-island"]

        status, data = _request(base, "/api/lab/import", method="POST", payload={"slug": "rain-island"})
        assert status == 200
        assert data["file"] == "lab/rain-island.html"
        assert data["origin"]["remix_of"] == "rain-island"
        state = data["state"]
        proto = next(row for row in state["prototypes"] if row["name"] == "rain-island.html")
        assert proto["origin"]["author"] == "jhaoz833"
        assert any(item["source"] == "fudao" for item in state["inspirations"])

        status, data = _request(base, "/api/lab/import", method="POST", payload={"slug": "not-there"})
        assert status == 404 and "没有找到" in data["error"]
        status, data = _request(base, "/api/lab/import", method="POST", payload={"slug": "INVALID!!"})
        assert status == 400 and "看不懂" in data["error"]
    finally:
        server.shutdown()
        server.server_close()


def test_http_import_requires_workspace_and_handles_unreachable(tmp_path, monkeypatch):
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost,::1")
    server, base = _start_server(tmp_path, tmp_path / "ws", auto_add=False)
    try:
        status, data = _request(base, "/api/lab/import", method="POST", payload={"slug": "rain-island"})
        assert status == 409 and "工作区" in data["error"]
    finally:
        server.shutdown()
        server.server_close()

    # 连不上浮岛：502 且不炸服务
    monkeypatch.setenv("ZGENT_FUDAO_BASE", "http://127.0.0.1:9")
    server2, base2 = _start_server(tmp_path / "b", tmp_path / "ws2")
    try:
        status, data = _request(base2, "/api/lab/community")
        assert status == 502 and "连不上浮岛" in data["error"]
        status, data = _request(base2, "/api/lab/import", method="POST", payload={"slug": "rain-island"})
        assert status == 502
    finally:
        server2.shutdown()
        server2.server_close()


def test_lab_ui_wires_import_remix_and_skill():
    html = (WEB / "lab.html").read_text(encoding="utf-8")
    for marker in ('id="protoImportBtn"', 'id="importModal"', 'id="imRef"', 'id="imList"', 'id="exRemixOf"'):
        assert marker in html, marker
    script = (WEB / "lab.js").read_text(encoding="utf-8")
    for marker in ("/api/lab/community", "/api/lab/import", "maybeAutoImport", "exRemixOf", "proto-origin", "fudao:"):
        assert marker in script, marker
    skills = load_skills(ROOT / "skills")
    assert "从浮岛导入" in skills["creative-lab"].body
    assert "remix_of" in skills["publish-fudao"].body
