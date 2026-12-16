"""浮岛岛民作品（community plays）：从浮岛拉取已上架作品，复检后导入工作区 lab/ 作为二创起点。

链路：浮岛（jhaoz833.github.io）静态数据 community_plays.json + community_plays_assets.json
  → Zgent 只按 slug 取；URL 里的主机名必须与配置的浮岛地址一致（避免拿用户输入去 fetch 任意地址）
  → 逐件复检：schema、slug、6 项上岛校验、体积、sha256 与清单一致
  → 写入 <工作区>/lab/<slug>.html（重名则 <slug>-remix.html），记录 .zgent/lab/imports.json 的改编来源
  → 同时在灵感账本记一条 source="fudao" 的灵感，方便直接交给 Zgent 改编。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from . import __version__
from . import lab as lab_store
from . import plays as plays_store

DEFAULT_BASE = "https://jhaoz833.github.io"
DEFAULT_HOST = "jhaoz833.github.io"
CATALOG_PATH = "/data/community_plays.json"
ASSETS_PATH = "/data/community_plays_assets.json"
CATALOG_SCHEMA = "fudao.plays/1"
MAX_JSON_BYTES = 2 * 1024 * 1024
TIMEOUT = 12
MAX_CATALOG = 60
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,40}$")
_PLAY_PATH_RE = re.compile(r"/lab/plays/([a-z0-9][a-z0-9-]{1,40})/?$")


class CommunityError(Exception):
    """导入失败：带 HTTP 状态码，服务端直接转成 JSON 错误。"""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


def fudao_base() -> str:
    """浮岛静态站地址；测试或自建镜像可用 ZGENT_FUDAO_BASE 覆盖。"""
    raw = os.environ.get("ZGENT_FUDAO_BASE", "").strip() or DEFAULT_BASE
    parsed = urlsplit(raw)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise CommunityError("浮岛地址配置无效（ZGENT_FUDAO_BASE 需要 http/https 地址）", 500)
    return raw.rstrip("/")


def extract_slug(ref: str) -> str:
    """从「slug / 站内路径 / 完整浮岛链接」里取出作品 slug；不拿用户给的 host 去请求。"""
    text = str(ref or "").strip()
    if not text:
        raise CommunityError("请粘贴浮岛作品链接，或填写作品 slug")
    if SLUG_RE.match(text):
        return text
    if "://" in text:
        parsed = urlsplit(text)
        if parsed.scheme not in {"http", "https"}:
            raise CommunityError("只支持浮岛网页链接（http/https）")
        allowed = {urlsplit(fudao_base()).netloc.lower(), DEFAULT_HOST}
        if parsed.netloc.lower() not in allowed:
            raise CommunityError("只支持从浮岛（" + " / ".join(sorted(allowed)) + "）导入作品")
        path = parsed.path
    else:
        path = text.split("#", 1)[0].split("?", 1)[0]
    match = _PLAY_PATH_RE.search(path.rstrip("/"))
    if not match:
        raise CommunityError("看不懂这个链接：应为 .../lab/plays/<slug>，或直接填 slug")
    return match.group(1)


def _get_bytes(url: str) -> bytes:
    request = Request(url, headers={"User-Agent": f"Zgent/{__version__}", "Accept": "application/json"})
    try:
        with urlopen(request, timeout=TIMEOUT) as response:
            data = response.read(MAX_JSON_BYTES + 1)
    except HTTPError as exc:
        raise CommunityError(f"浮岛返回 {exc.code}，请稍后再试", 502) from None
    except (URLError, TimeoutError, OSError):
        raise CommunityError("连不上浮岛：请检查网络后再试", 502) from None
    if len(data) > MAX_JSON_BYTES:
        raise CommunityError("浮岛返回的数据过大", 502)
    return data


def _get_json(base: str, path: str) -> Any:
    try:
        return json.loads(_get_bytes(base + path).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise CommunityError("浮岛返回的数据格式不对", 502) from None


def _clean_catalog(meta: Any) -> list[dict[str, Any]]:
    if not isinstance(meta, dict) or meta.get("schema") != CATALOG_SCHEMA:
        raise CommunityError(f"浮岛作品索引格式不匹配（需要 {CATALOG_SCHEMA}）", 502)
    raw_plays = meta.get("plays")
    if not isinstance(raw_plays, list):
        raise CommunityError("浮岛作品索引缺少 plays 列表", 502)
    plays: list[dict[str, Any]] = []
    for item in raw_plays[:MAX_CATALOG]:
        if not isinstance(item, dict):
            continue
        slug = str(item.get("slug") or "")
        if not SLUG_RE.match(slug):
            continue
        author = item.get("author") if isinstance(item.get("author"), dict) else {}
        verify = item.get("verify") if isinstance(item.get("verify"), dict) else {}
        palette = item.get("palette") if isinstance(item.get("palette"), list) else []
        tags = item.get("tags") if isinstance(item.get("tags"), list) else []
        remix_of = str(item.get("remix_of") or "")
        plays.append({
            "slug": slug,
            "title": str(item.get("title") or slug)[:60],
            "summary": str(item.get("summary") or "")[:160],
            "author": {
                "github": str(author.get("github") or "")[:39],
                "display": str(author.get("display") or "岛民")[:24],
            },
            "tags": [str(tag)[:12] for tag in tags[:5]],
            "controls": str(item.get("controls") or "")[:60],
            "license": str(item.get("license") or "")[:20],
            "palette": [str(color)[:7] for color in palette[:2]],
            "remix_of": remix_of if SLUG_RE.match(remix_of) else None,
            "featured": bool(item.get("featured")),
            "verify": {
                "passed": int(verify.get("passed") or 0),
                "total": int(verify.get("total") or 0),
                "sha256": str(verify.get("sha256") or ""),
            },
        })
    return plays


def fetch_catalog(base: str | None = None) -> list[dict[str, Any]]:
    """拉取浮岛已上架作品清单（已做字段裁剪）。"""
    root = base or fudao_base()
    return _clean_catalog(_get_json(root, CATALOG_PATH))


def _unique_target(lab_dir: Path, slug: str) -> Path:
    lab_dir.mkdir(parents=True, exist_ok=True)
    root = lab_dir.resolve()
    candidates = [f"{slug}.html", f"{slug}-remix.html"] + [f"{slug}-remix-{i}.html" for i in range(2, 10)]
    for name in candidates:
        target = (root / name).resolve()
        if target.parent == root and not target.exists():
            return target
    raise CommunityError("lab/ 里同名改编文件太多了，先整理一下再导入")


def import_play(workspace: Path, ref: str) -> dict[str, Any]:
    """按引用（slug / 链接）从浮岛导入一件作品到 <工作区>/lab/。"""
    root = Path(workspace).resolve()
    base = fudao_base()
    slug = extract_slug(ref)
    catalog = fetch_catalog(base)
    play = next((item for item in catalog if item["slug"] == slug), None)
    if play is None:
        raise CommunityError(f"浮岛展台上没有找到作品 {slug}", 404)
    expected_sha = play["verify"]["sha256"]
    if not re.fullmatch(r"[0-9a-f]{64}", expected_sha):
        raise CommunityError("浮岛清单缺少作品哈希，已拒绝导入", 502)

    assets = _get_json(base, ASSETS_PATH)
    if not isinstance(assets, dict):
        raise CommunityError("浮岛作品数据格式不对", 502)
    html = assets.get(slug)
    if not isinstance(html, str) or not html.strip():
        raise CommunityError("浮岛没有返回这件作品的 HTML", 502)
    data = html.encode("utf-8")
    if len(data) > plays_store.MAX_BYTES:
        raise CommunityError("作品超过 300 KB 上限，无法导入", 400)
    actual_sha = hashlib.sha256(data).hexdigest()
    if actual_sha != expected_sha:
        raise CommunityError("作品哈希与浮岛清单不一致（可能被改过），已拒绝导入", 400)
    checks = plays_store.analyze_html(html, len(data))
    if not all(item["ok"] for item in checks):
        failed = "、".join(item["label"] for item in checks if not item["ok"])
        raise CommunityError(f"作品没通过上岛校验（{failed}），已拒绝导入", 400)

    lab_dir = root / lab_store.PROTOTYPE_DIR
    target = _unique_target(lab_dir, slug)
    target.write_bytes(data)
    filename = target.name
    origin = {
        "slug": slug,
        "title": play["title"],
        "author": play["author"]["github"] or play["author"]["display"],
        "author_display": play["author"]["display"],
        "remix_of": slug,
        "sha256": actual_sha,
        "imported_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    lab_store.record_import(root, filename, origin)
    record = lab_store.add_inspiration(
        root,
        f"改编浮岛作品《{play['title']}》：{play['summary'] or play['controls']}".strip(),
        source="fudao",
        module="岛民作品",
        meta={
            "play": slug,
            "title": play["title"],
            "author": origin["author"],
            "file": filename,
            "remix_of": slug,
        },
    )
    return {
        "file": f"{lab_store.PROTOTYPE_DIR}/{filename}",
        "filename": filename,
        "play": play,
        "origin": origin,
        "checks": checks,
        "inspiration": record,
    }
