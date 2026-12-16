"""上岛包（fudao.play/1）：校验、清单、封面、导出接口与 /lab 上架弹窗接线。"""

from __future__ import annotations

import hashlib
import io
import json
import re
import threading
import zipfile
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from zgent import plays
from zgent.config import Config
from zgent.server import ZgentServer
from zgent.skills import load_skills

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "zgent" / "web"

GOOD_HTML = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>雨岛 · 会变成星星的雨</title>
<meta name="description" content="点一下雨滴，它会停在半空变成星星。">
</head><body style="background:#0b1026;color:#f5d9a0">
<canvas id="c"></canvas><script>
const c = document.getElementById('c');
c.addEventListener('pointerdown', () => { console.log('lit'); });
</script></body></html>
"""


def _workspace(tmp_path: Path, html: str = GOOD_HTML, name: str = "rain-island.html") -> Path:
    ws = tmp_path / "ws"
    (ws / "lab").mkdir(parents=True, exist_ok=True)
    (ws / "lab" / name).write_text(html, encoding="utf-8")
    return ws


def _start(tmp_path: Path, workspace: Path) -> tuple[ZgentServer, str]:
    config = Config(workspace=workspace, provider="mock", app_dir=tmp_path / "app")
    server = ZgentServer(("127.0.0.1", 0), config)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def _post(base: str, path: str, payload: dict):
    request = Request(
        base + path,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=20) as response:
            return response.status, dict(response.headers), response.read()
    except HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read()


def test_analyze_html_passes_good_prototype():
    checks = plays.analyze_html(GOOD_HTML, len(GOOD_HTML.encode("utf-8")))
    assert [item["id"] for item in checks] == [
        "single-file", "no-external-url", "has-title", "has-description", "interactive", "size-ok",
    ]
    assert all(item["ok"] for item in checks), checks
    assert all(item["label"] and item["note"] for item in checks)


def test_analyze_html_rejects_each_bad_case():
    def failed(html: str, size: int | None = None) -> set[str]:
        data = html.encode("utf-8")
        return {item["id"] for item in plays.analyze_html(html, len(data) if size is None else size) if not item["ok"]}

    assert failed(GOOD_HTML.replace("</head>", '<script src="https://cdn.example/x.js"></script></head>')) >= {"single-file", "no-external-url"}
    assert failed(GOOD_HTML.replace("</body>", '<img src="https://pic.example/a.png"></body>')) == {"no-external-url"}
    assert failed(GOOD_HTML.replace("</body>", '<script src="//cdn.example/x.js"></script></body>')) >= {"no-external-url"}
    assert failed(re.sub(r"<title>.*?</title>", "", GOOD_HTML)) == {"has-title"}
    assert failed(re.sub(r'<meta name="description"[^>]*>', "", GOOD_HTML)) == {"has-description"}
    static = '<!doctype html><title>静</title><meta name="description" content="只有文字"><p>不能玩</p>'
    assert failed(static) == {"interactive"}
    assert failed(GOOD_HTML, size=plays.MAX_BYTES + 1) == {"size-ok"}


def test_description_meta_supports_reversed_attribute_order():
    html = '<title>T</title><meta content="倒序也能读" name="description"><button>go</button>'
    checks = {item["id"]: item for item in plays.analyze_html(html, len(html))}
    assert checks["has-description"]["ok"] is True
    assert checks["has-title"]["ok"] is True
    assert checks["interactive"]["ok"] is True


def test_palette_and_slug_helpers():
    palette = plays.extract_palette(GOOD_HTML)
    assert len(palette) == 2 and all(re.fullmatch(r"#[0-9a-f]{6}", color) for color in palette)
    assert "#0b1026" in palette  # 深色底
    assert "#f5d9a0" in palette  # 亮色强调
    assert plays.extract_palette("<p>no colors</p>") == ["#0b1026", "#f5d9a0"]
    assert plays.slug_from_name("Rain_Island!!.html") == "rain-island"
    assert plays.slug_from_name("雨岛.html").startswith("play-")
    assert plays.SLUG_RE.match(plays.slug_from_name("雨岛.html"))


def test_resolve_prototype_rejects_escape_and_non_lab(tmp_path: Path):
    ws = _workspace(tmp_path)
    (ws / "notes.html").write_text("<title>x</title>", encoding="utf-8")
    assert plays.resolve_prototype(ws, "lab/rain-island.html")[0] == "lab/rain-island.html"
    for bad in ("../evil.html", "lab/../notes.html", "notes.html", "lab/x.txt", "/etc/passwd", ""):
        if bad == "lab/x.txt":
            (ws / "lab" / "x.txt").write_text("x", encoding="utf-8")
        with pytest.raises(plays.PlayError):
            plays.resolve_prototype(ws, bad)


def test_draft_export_bundle_roundtrip(tmp_path: Path):
    ws = _workspace(tmp_path)
    draft = plays.draft_payload(ws, "lab/rain-island.html")
    assert draft["slug"] == "rain-island" and draft["playable"] is True and len(draft["checks"]) == 6
    assert draft["title"] == "雨岛 · 会变成星星的雨"
    assert draft["summary"] == "点一下雨滴，它会停在半空变成星星。"
    assert draft["controls"] == "点击画面"

    manifest, files, archive = plays.export_bundle(ws, "lab/rain-island.html", {
        "slug": "rain-island",
        "author_github": "@jhaoz833",
        "tags": "雨, 星星，点击 #光影",
        "license": "CC-BY-4.0",
        "controls": "点落下的雨滴",
        "source": {"skill": "creative-lab", "module": "银河漫游", "inspiration": "galaxy:环佩"},
    })
    assert manifest["schema"] == "fudao.play/1"
    assert manifest["author"] == {"github": "jhaoz833", "display": "jhaoz833"}
    assert manifest["tags"] == ["雨", "星星", "点击", "光影"]
    assert manifest["controls"] == "点落下的雨滴"
    assert manifest["source"]["inspiration"] == "galaxy:环佩"
    assert manifest["verify"]["playable"] is True
    assert len(manifest["verify"]["checks"]) == 6
    assert manifest["sha256"] == hashlib.sha256(files["entry.html"]).hexdigest()
    assert manifest["entry"] == "entry.html"
    assert files["cover.svg"].startswith(b"<svg") and "雨岛" in files["cover.svg"].decode("utf-8")
    assert "community-plays" in files["README.md"].decode("utf-8")

    with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
        names = sorted(bundle.namelist())
        assert names == [
            "rain-island/README.md", "rain-island/cover.svg",
            "rain-island/entry.html", "rain-island/manifest.json",
        ]
        stored = json.loads(bundle.read("rain-island/manifest.json").decode("utf-8"))
        assert stored == manifest


def test_export_refuses_failed_checks_and_bad_fields(tmp_path: Path):
    ws = _workspace(tmp_path, GOOD_HTML.replace("</body>", '<img src="https://x.example/a.png"></body>'), "leaky.html")
    with pytest.raises(plays.PlayChecksFailed) as failed:
        plays.export_bundle(ws, "lab/leaky.html", {"summary": "有外链"})
    assert any(item["id"] == "no-external-url" and not item["ok"] for item in failed.value.checks)

    ws2 = _workspace(tmp_path / "b")
    base = {"slug": "rain-island", "tags": [], "license": "CC-BY-4.0"}
    with pytest.raises(plays.PlayError):
        plays.export_bundle(ws2, "lab/rain-island.html", {**base, "title": ""})
    with pytest.raises(plays.PlayError):
        plays.export_bundle(ws2, "lab/rain-island.html", {**base, "slug": "坏 Slug"})
    with pytest.raises(plays.PlayError):
        plays.export_bundle(ws2, "lab/rain-island.html", {**base, "author_github": "not a user!"})
    with pytest.raises(plays.PlayError):
        plays.export_bundle(ws2, "lab/rain-island.html", {**base, "license": "WTFPL"})


def test_manifest_and_cover_for_empty_author_and_special_title(tmp_path: Path):
    html = (
        '<!doctype html><html><head><title>一个特别特别长的作品名字会换行显示吗</title>'
        '<meta name="description" content="简介"><meta name="viewport" content="width=device-width">'
        '</head><body><input type="range"><script>document.addEventListener("input",()=>{});</script></body></html>'
    )
    ws = _workspace(tmp_path, html, "long-name.html")
    manifest, files, _ = plays.export_bundle(ws, "lab/long-name.html", {"summary": "简介", "tags": []})
    assert manifest["author"]["display"] == "匿名岛民" and manifest["author"]["github"] == ""
    svg = files["cover.svg"].decode("utf-8")
    assert svg.count("<text") >= 4 and "&amp;" not in svg  # 没被注入未转义内容
    assert manifest["palette"][0].startswith("#")


def test_http_draft_and_export_flow(tmp_path: Path):
    ws = _workspace(tmp_path)
    server, base = _start(tmp_path, ws)
    try:
        with urlopen(base + "/api/lab/export/draft?path=lab%2Frain-island.html", timeout=20) as res:
            draft = json.loads(res.read())
        assert draft["slug"] == "rain-island" and draft["playable"] is True

        status, headers, body = _post(base, "/api/lab/export", {
            "path": "lab/rain-island.html", "slug": "rain-island", "summary": "点雨滴变星星",
            "title": "雨岛", "author_github": "jhaoz833", "tags": "雨,星星", "license": "CC-BY-4.0",
        })
        lower = {key.lower(): value for key, value in headers.items()}
        assert status == 200
        assert lower["content-type"] == "application/zip"
        assert 'filename="rain-island-fudao-play.zip"' in lower["content-disposition"]
        assert lower["x-zgent-play-slug"] == "rain-island"
        assert lower["x-zgent-play-checks"] == "6/6"
        with zipfile.ZipFile(io.BytesIO(body)) as bundle:
            manifest = json.loads(bundle.read("rain-island/manifest.json").decode("utf-8"))
        assert manifest["title"] == "雨岛" and manifest["author"]["github"] == "jhaoz833"

        # 校验失败：400 并逐项返回
        bad_ws_ok = (ws / "lab" / "static.html")
        bad_ws_ok.write_text('<html><title>静</title><meta name="description" content="静态"><p>x</p></html>', encoding="utf-8")
        status, _, body = _post(base, "/api/lab/export", {"path": "lab/static.html", "summary": "静态"})
        data = json.loads(body)
        assert status == 400 and "checks" in data
        assert any(item["id"] == "interactive" and not item["ok"] for item in data["checks"])

        # 目录穿越被拒
        status, _, body = _post(base, "/api/lab/export", {"path": "../outside.html"})
        assert status == 400 and "error" in json.loads(body)

        # 草稿接口也拒绝目录外路径
        try:
            urlopen(base + "/api/lab/export/draft?path=..%2Fsecret.html", timeout=10)
            raise AssertionError("should be 400")
        except HTTPError as exc:
            assert exc.code == 400
    finally:
        server.shutdown()
        server.server_close()


def test_lab_ui_wires_publish_and_skill_discoverable():
    html = (WEB / "lab.html").read_text(encoding="utf-8")
    for marker in ('id="exportModal"', 'id="exTitleInput"', 'id="exSlug"', 'id="exGithub"', 'id="exTags"', 'id="exChecks"', 'id="exSubmit"'):
        assert marker in html, marker
    script = (WEB / "lab.js").read_text(encoding="utf-8")
    for marker in ("openExport", "submitExport", "/api/lab/export", "/api/lab/export/draft", "上架浮岛", "fudao-play.zip"):
        assert marker in script, marker
    skills = load_skills(ROOT / "skills")
    assert "publish-fudao" in skills
    assert "fudao.play/1" in skills["publish-fudao"].body


@pytest.mark.skipif(__import__("shutil").which("node") is None, reason="没装 node，跳过 JS 语法检查")
def test_lab_js_still_parses(tmp_path: Path):
    import subprocess

    result = subprocess.run(["node", "--check", str(WEB / "lab.js")], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
